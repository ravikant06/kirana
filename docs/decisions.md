# Design decisions

One entry per decision: what we chose, why, and what it costs.
New decisions go at the bottom. A reversed decision stays here, marked as superseded.

## Stage 1

**D1. Inventory is its own table, keyed by product ID.**
Stock changes on every order; product details change rarely. Separating them keeps
stock locks from blocking product edits (Stage 3) and lets product data be cached
without stock invalidating it constantly (Stage 4).
Inventory is created in the same transaction as its product.

**D2. Order lines snapshot product name and price.**
An order records what was true at purchase time. Renames and price changes must not
rewrite history.

**D3. Money is `double` / `DOUBLE PRECISION`.**
Chosen for simplicity during learning. Known cost: binary floating point cannot
represent most decimal amounts exactly, so totals can drift. Revisit when it bites.

**D4. Cart is stored in the database: `carts` header plus `cart_items`.**
Works across devices. The header holds cart-level data (future coupons, discounts)
without repeating it per line. One cart per user for life; checkout deletes the items.
Cart lines hold no price: the cart shows the current price.

**D5. Orders use header–detail: `orders` plus `order_items`.**
Cart lines and order lines look alike but have opposite lifecycles (mutable and
short-lived vs immutable and kept for years). Order lines are copied at checkout,
never referenced from the cart. A table (not jsonb) keeps per-product queries,
foreign keys, and indexes simple.

**D6. IDs come from Postgres sequences.**
One database hands out every ID, so many app instances cannot collide. Globally
unique IDs across databases become a question only with sharding (Stage 12).
Sequences increment by 50 to match Hibernate's pooled allocation.

**D7. Browsers upload images directly to MinIO using a presigned POST policy.**
Image bytes never pass through the backend. Because the backend never sees the
bytes, the storage layer enforces the rules: the signed policy fixes the object key,
requires an `image/*` content type, caps the size, and expires. Three steps:
request policy, upload, confirm. Images stay `PENDING` until confirmed.
Known gap: abandoned `PENDING` rows need a cleanup job (see Stage 8).

**D8. Products are soft-deleted (`deleted_at`).**
Past orders keep a valid product reference. Deleted products return 404 and are
left out of listings.

**D9. `GET /products/{id}/inventory` returns 404 for a missing or deleted product.**
"Does not exist" and "exists with zero stock" are different answers.

**D10. Packages are organized by layer** (`controller`, `service`, `repository`, ...).
Simple and familiar. Expected cost: nothing stops cross-domain coupling, which we
will measure when splitting services in Stage 9.

**D11. One repository for frontend, backend, and infrastructure.**

**D12. Flyway owns the schema; Hibernate only validates it.**
Schema changes are explicit, versioned SQL. `ddl-auto=validate` makes the app refuse
to start if entities and tables disagree.

**D13. Local object storage is the `pgsty/minio` community fork.**
Upstream MinIO stopped publishing images and was archived in 2026. The backend talks
the S3 API, so switching servers later is a configuration change.

**D14. Price is accepted as text and validated as a decimal, then stored as `double`.** (Ravi)
Rules: a plain number, greater than 0, at most 2 decimal places, at most 10,000,000.
Parsed with `BigDecimal` so "12.345" is rejected exactly; a JSON number is accepted too.
Cost: a custom validator instead of a one-line annotation.

**D15. Email uniqueness is enforced only by the database index.** (Ravi)
The service inserts and translates a violation of `uq_users_email_lower` into 409.
No "does it exist?" query first: that check-then-act is racy. Cost: the code has to
recognise the constraint by name.

**D16. Soft-deleted products are filtered by explicit repository methods.** (Ravi)
`findByIdAndDeletedAtIsNull`, not a global `@SQLRestriction`. Visible at each call site;
old orders and carts can still load a deleted product. Cost: a new query can forget it.

**D17. The backend does not enforce the upload size; the signed policy does.**
`sizeBytes` in the upload request is the client's claim and is only checked to be positive.
Rejecting on it would stop honest clients and never a dishonest one. Confirm records the
real size from `statObject`, and confirming an active image again just returns it.

**D18. Deleting an image removes the row first, then the object.**
If the object delete fails, the result is an invisible orphan file (costs storage), never a
row pointing at a missing file (a broken image). Orphans join the Stage 8 cleanup job.

**D19. Cart rules.**
Stock is not checked when adding (it can change before checkout). Lines of deleted products
are hidden, skipped at checkout and cleared by it, so the total shown is the total charged.
At most 99 units per line. `GET /cart` never creates a cart. Removing a line is idempotent.

**D20. Another user's order is 404, not 403.** Do not confirm that the ID exists.

**D21. Product listing: newest first, size clamped to 1–100, three queries per page.**
Products, then stock and thumbnails for the whole page in one query each (no N+1).
The deliberate N+1 is kept for `GET /orders` (experiment 5).

## Stage 2

**D22. Per-request SQL metrics in response headers.** `X-Query-Count` and `X-DB-Time-Ms`,
from a JDK-proxy wrapper around the DataSource (`com.kirana.diagnostics`, a new package
for measurement only) and a filter. Shown in the UI Requests panel. Cost: responses are
buffered so headers can follow the body; on/off with `kirana.diagnostics.query-metrics`.

**D23. The Stage 2 dataset lives in the everyday `kirana` database.** (Ravi)
About 1M orders and 3M lines from `infra/seed/seed.sql`, so the UI shows the real effect.
Cost: resetting to a small database means `docker compose down -v`.

**D24. `pg_stat_statements` is preloaded in the compose Postgres.** Per-statement call
counts and total time. Cost: a little overhead on every statement; fine locally.

**D25. V2 indexes, each tied to a measured query.** (Ravi)
`orders (user_id, created_at DESC, id DESC)`, `product_images (product_id)`, and a partial
`products (created_at DESC, id DESC) WHERE deleted_at IS NULL`. Not indexed:
`order_items.product_id`, `cart_items.product_id` (no query uses them; they would only
slow inserts). Cost: plain `CREATE INDEX` blocks writes while it builds; production would
use `CONCURRENTLY` in a non-transactional migration.

**D26. Product listing keeps OFFSET pagination and the exact count.** (Ravi)
Page numbers in the UI need OFFSET. Known cost, measured: the last page still walks every
index entry before it (25 ms), and `count(*)` still reads all live products (8 ms) because
counting 98% of a table is a full scan whichever path Postgres takes.

**D27. `GET /users` is a bounded search: `?q=&limit=` (default 20, max 50), newest first.** (Ravi)
Substring match on name or email, with LIKE wildcards escaped. The shopper dropdown became
a search box. Cost: a leading `%` cannot use a B-tree index, so it scans users (fine at 50k).

**D28. Order history and one order load their lines with `JOIN FETCH`.** (Ravi)
One statement instead of 1 + N. Cost: cannot be paginated; switch to "IDs first, then
lines" if order history is ever paged.

**D29. `ProductService.list()` runs at REPEATABLE READ, read-only.** (Ravi)
Page, count, stock and thumbnails come from one snapshot (fixes P7). Free in Postgres for
read-only transactions.

**D30. Lost updates (P8) stay until Stage 3.** (Ravi)
`InventoryService.adjust`, `OrderService.place` and `CartService.add` read, compute in Java
and write back. Demonstrated by `infra/perf/isolation_demo.py` (100 concurrent +1 → 9).

**D31. No storage call runs inside a database transaction.** (Ravi)
Image request and confirm use `TransactionTemplate`: short DB step, storage call with no
connection held, short DB step. Cost: confirm is no longer one atomic unit; a concurrent
confirm is handled by re-checking the status in the last step.

**D32. Pool: 10 connections, 3 s connection timeout, 503 "Database busy" when exhausted.** (Ravi)
Fails fast instead of a 30 s hang and a 500. Pool size can be overridden with `DB_POOL_SIZE`.

## Stage 3

Rule used for every fix: atomic when the database can decide from one row; optimistic when
the conflict spans requests; pessimistic when code must read, then decide, and traffic is low.

**D33. Stock adjustment is one atomic statement (R1).** (Ravi)
`quantity = quantity + :delta WHERE quantity + :delta >= 0`; 0 rows → 409. Concurrent
adjustments all apply (100 concurrent +1 → 100; was 9). `set` stays last-writer-wins by design.

**D34. Checkout takes stock with an atomic conditional decrement per line (R2).** (Ravi)
`quantity = quantity - :q WHERE quantity >= :q`, lines in product-id order (no deadlocks),
after the order is built (short lock hold). Not optimistic: under contention buyers would
fail while stock remains. Cost: bypasses the persistence context; a hot product still
serialises on its row lock, which flash-sale designs move off the row (later stages).

**D35. Product edits use optimistic locking with a client-held version (R3).** (Ravi)
`products.version` (V3), returned in `ProductDetail`, required in PUT. Stale → 409
"Product changed", never retried automatically: a retry would re-apply the stale form.

**D36. Cart add is an atomic upsert; cart creation is insert-if-absent (R4, R5).** (Ravi)
`INSERT ... ON CONFLICT DO UPDATE SET quantity = quantity + excluded.quantity` (max 99), and
`INSERT INTO carts ... ON CONFLICT (user_id) DO NOTHING`. Cost: native SQL; nextval() runs
even when nothing is inserted, so IDs have gaps.

**D37. Image confirm locks the product row; a unique index guards positions (R6).** (Ravi)
`SELECT ... FOR UPDATE` on the product before choosing the next position, plus
`UNIQUE (product_id, position) WHERE status = 'ACTIVE'`. Pessimistic because the choice
needs a read (max position) and a subquery takes no lock; traffic is tiny.

**D38. Stage 3 Java-lock experiments were explained, not run.** (Ravi)
`synchronized`/`ReentrantLock` fail across instances and release before the proxy commits;
covered in discussion. Concurrency tests use `ExecutorService` + `CountDownLatch`.

## Stage 4

**D39. Redis 8 in compose, host port 6380, no persistence, allkeys-lru at 256 MB.** (Ravi)
Everything in Redis can be rebuilt from Postgres. Port 6380 because a local Redis on 6379
silently captured the app's traffic during the build. `valkey/valkey:8` is a drop-in swap.

**D40. Explicit cache-aside for product details (`product:v1:{id}`, 10 min ± 20%).** (Ravi)
Hand-written with `StringRedisTemplate`, not `@Cacheable`. Cached: product fields and image
object keys. Not cached: stock (one fresh PK read) and signed URLs (they expire in 1 h).
Evicted after commit on create/update/delete and image confirm/delete. Single-flight lock
on a miss (stampede), "not found" cached 60 s (penetration). Reads run outside transactions.

**D41. Product list pages are cached whole for 30 s, TTL-only.** (Ravi)
One new product shifts every page, so precise eviction is impractical. A new or edited
product, and list stock, can be 30 s stale; the product page and checkout are always fresh.

**D42. Redis failures fail open.** (Ravi)
200 ms command timeout; any error means "no answer": serve from Postgres, allow the request,
skip the flash-sale gate. `X-Cache: BYPASS` shows it. The shop stays up without Redis.

**D43. Token-bucket rate limits per shopper on writes.** (Ravi)
`POST /orders` 5 per minute, cart writes 20 per 10 s, as Lua scripts (atomic across
instances). 429 with `Retry-After`. Fixed and sliding window are kept only as comparisons.

**D44. Flash-sale gate: Redis decides winners, Postgres confirms them.** (Ravi)
Admin arms a sale per product (`POST /products/{id}/flash-sale`), copying DB stock to
`flash:stock:{id}`. Checkout takes units with an atomic Lua check-and-decrement before any
transaction; refused buyers cost one cart query. The Stage 3 conditional UPDATE stays the
final guard, and units are given back if the database refuses. The gate can only be stricter
than the database (restocks need a re-arm), never looser.

## Stage 5

**D45. Payments go through a `PaymentGateway` port; one Razorpay-style client serves both
Razorpay test mode and payment-mock.** (Ravi) The mock imitates Razorpay's Orders API, hosts a
checkout page and can be made slow, down, flaky or hanging. Razorpay keys live in
`backend/.env` (git-ignored). The browser pays; the server verifies the HMAC-SHA256
signature in constant time, so a forged "success" is rejected.

**D46. Checkout is a saga; an order is a state machine.** (Ravi) `CREATED` means "awaiting
payment, stock held" for 10 minutes; then `PAID`, `CANCELLED` (shopper) or `FAILED`
(window expired). Every move out of `CREATED` is one conditional UPDATE, so each step is
idempotent and concurrent settlers cannot double-apply. Only the caller that closes an
order releases its stock. A declined payment does not close the order: the shopper may
retry until it expires. (Refines the Stage 5 plan's "declined → FAILED".)

**D47. Unknown is not failed: a reconciler and an expiry job settle unpaid orders.** Every
30 s, orders unpaid for over a minute are checked with the gateway; expired ones are checked
once more, then released. A payment arriving after an order closed is flagged
(`PaymentAfterClose`) for a refund. Gap: with many instances each runs the jobs (Stage 8).

**D48. Order events go through an `OrderEvents` seam, in-process after commit for now.**
Stage 6 swaps the implementation for an outbox relayed to Kafka. Orchestration vs
choreography for the Kafka saga is decided in Stage 6 (hybrid recommended).

**D49. Explicit timeouts on every remote call.** Payment connect 1 s / read 2 s, MinIO
connect 1 s / read 5 s (SDK default: 5 minutes), Redis 200 ms, DB pool 3 s. URL signing
uses a separate MinIO client with a fixed region, so it needs no network. Measured cost: a
gateway slower than 2 s now fails ("pay later") where it used to succeed slowly. Set the
timeout from the dependency's measured p99, not a guess.

**D50. Retries only for idempotent calls, with exponential backoff and jitter, outside the
breaker.** Payment `createOrder`/`fetchStatus` (keyed by our order id): 3 attempts,
~200 ms then ~400 ms, ±50%. MinIO stat/delete: 2 attempts. Redis: none (fail open).

**D51. Circuit breakers per dependency (Resilience4j functional API).** Payment per provider
(slow calls count as failures; 5 of 10 opens it for 15 s), Redis (time-based; an open breaker
looks like "Redis down" so fail-open paths skip the 200 ms wait), MinIO. States are visible in
`/system/status` and the Resilience lab.

**D52. Checkout bulkhead: 20 concurrent checkouts, the 21st gets 503 "Checkout busy".**
Protects browsing from a checkout pile-up. `kirana.resilience.enabled=false` turns D50–D52 off
for measurements.

**D53. Chaos tooling is dev-only.** Toxiproxy in compose; the `chaos` profile routes the
backend's Redis, MinIO and payment traffic through it. The Resilience lab (Manage) drives
payment-mock's mode and Toxiproxy faults and resets breakers.

**D54. Money becomes paise with `BigDecimal` at the gateway boundary.** `double` (D3) stays
inside Kirana for now; `120.10 × 100` in floating point is `12009.99…`, so the conversion goes
through the decimal string with HALF_UP rounding.

**D55. One gateway order per Kirana order, stored and reused; never rely on the gateway to
de-duplicate.** Tested: real Razorpay creates a new order for a repeated receipt (the mock
does not), so "Pay now" re-creating it handed the browser an order we never stored and verify
rejected a real payment. Now `request()` reuses the attached gateway order; if two requests
race, the one attached first wins and the other's is left unused (it expires unpaid at the
gateway). A concurrent duplicate checkout of the same cart (two tabs) is rolled back by
Hibernate's row-count check on the cart-line delete and now answers 409 "Checkout already in
progress". Both are stopgaps: Stage 7 adds a client idempotency key that returns the first
order instead.

## Stage 6

**D56. Kafka: one Apache Kafka 4.1 broker in KRaft mode, plus Kafka UI.** (Ravi) Topics are
created by the backend (`NewTopic` beans), never automatically by the broker. `orders.v1` has 3
partitions, keyed by order id. Producer: `acks=all`, idempotent, 10 s delivery timeout. Spring
for Apache Kafka with explicit settings. `kirana.kafka.enabled` switches Kafka off (most tests).
Cost: one broker means replication factor 1 (production uses 3).

**D57. Order events go through a transactional outbox, relayed to Kafka by a polling publisher.**
(Ravi) `OutboxOrderEvents` inserts the event in the caller's transaction; `OutboxRelay` sends
waiting rows every 0.5 s (`FOR UPDATE SKIP LOCKED`, stop at the first failure to keep per-order
order), keyed by order id, with `event-id`/`event-type` headers. At-least-once: consumers
dedupe by `eventId`. Scheduler pool raised to 3 threads. Costs: the relay waits on Kafka inside a
transaction (scheduler thread only); published rows are not cleaned up yet.

**D58. Gateway webhooks enter through the outbox onto `payments.v1`; a Kafka consumer applies
them.** (6c) The endpoint verifies the HMAC signature over the raw body, finds the order, writes
one outbox row (topic `payments.v1`, key = our order id) and answers 200 only after that
commits. The outbox event id is a name-based UUID of the gateway's event id, so a redelivered
webhook hits the unique constraint and is recorded once. `PaymentEventsListener` (group
`kirana-payments`, manual offset commit after the database commit, 3 retries 1 s apart then
skip) applies them through `CheckoutSaga.applyPayment`. Consumer de-duplication uses an inbox
table, `processed_events (consumer, event_id)`, written in the same transaction as the work.
Costs: one more hop (~0.5 s relay latency); a skipped poison event is only logged (DLQ in 6f);
for these payment events the inbox is belt-and-braces, since the conditional updates are already
idempotent. It's there for consumers whose effects aren't idempotent (6d, 6e).

**D59. A late payment is recorded once on the order (`late_payment_id`), never flips it to
PAID, and raises `PaymentAfterClose` once.** (6c) Conditional `UPDATE … WHERE late_payment_id IS
NULL AND status IN (CANCELLED, FAILED)`. The browser, the webhook consumer and a new re-check job
(closed orders with a gateway order, checked every 2 min for `recheck-closed-for` = 30 min) can
all report it; only the first raises the refund event. The stock released on close is not taken
back. Cost: a second payment for the same closed order is not recorded (rare; the refund
consumer in 6d can look up all payments of the gateway order).

**D60. "Unknown" from the gateway does not close an order until a grace period passes.** (6c,
G3) Expiry on UNKNOWN postpones `payment_due_at` by 5 minutes (which also moves the order to the
back of the expiry queue, so these can't starve other orders) until `created_at + window +
unknown-grace` (1 h), then closes it with an error log; the re-check job keeps watching for 30
min after that. PENDING still closes immediately. Cost: the stock stays held up to an hour
longer when the gateway has lost the order.

**D61. The reconciler waits 10 min for gateways that send webhooks, 1 min for those that don't.**
(Ravi) Webhooks settle orders in about a second (6c), so polling is only the safety net.
`reconcile-after: 10m`; `reconcile-after-without-webhooks: 1m` applies to a gateway with no
webhook secret (Razorpay without a tunnel). Cost: a lost mock webhook is noticed after ~10 min.

**D62. Refunds: a `refunds` row per payment, then a leased, ask-first gateway call.** (Ravi, 6d)
The refund consumer (group `kirana-refunds`, on `orders.v1`, `PaymentAfterClose` only) writes the
inbox row and a `REQUESTED` refund row (`payment_id UNIQUE`) in one transaction, acknowledges,
then tries the gateway once. Calling the gateway: claim a 30 s lease (conditional UPDATE), ask
the gateway for the payment's refunds, create one only if there is none. The create call is
never retried automatically. Gateway down or timed out: the row stays `REQUESTED`; `RefundJobs`
tries again after the lease (every 15 s) and polls `PENDING` refunds older than 1 min. 4xx from
the gateway: `FAILED`, for a person. The gateway finishes refunds asynchronously: the
`refund.processed` webhook goes through the 6c path (`payments.v1`) and settles the row by
payment id. Full refunds only. Costs: a refund can wait up to ~45 s after a failed attempt; a
gateway refund that the mock forgot (restart) ends `FAILED`; a new consumer group replays all
of `orders.v1`, so old late payments get refunded too (intended).

**D63. Fulfilment: a consumer of `OrderPaid` calls an idempotent warehouse, retrying the same
record until it succeeds.** (6e) warehouse-mock (8091) de-duplicates by `Idempotency-Key:
kirana-order-{id}`, so the call is safe to repeat; the shipment id is recorded with a conditional
UPDATE (`WHERE shipment_id IS NULL`). No inbox and no intent row: the remote side is idempotent.
`FulfilmentListener` (group `kirana-fulfilment`) calls the warehouse before acknowledging; its
own container factory retries a `WarehouseUnavailableException` forever (1 s doubling to 30 s),
blocking the partition, because an outage affects every `OrderPaid` alike and the event is
durable. A 4xx (`WarehouseRejectedException`) is not retried: logged and skipped (DLQ in 6f).
The dual write is kept behind `kirana.fulfilment.mode: naive` (default `events`) to reproduce
it. Costs: during an outage, fulfilment of every order on that partition waits (visible as
lag); a poison record would block its partition if it were classified as retryable.

**D64. Records a consumer can't process go to a dead-letter topic, never dropped; re-drive is
manual.** (6f) `orders.v1-dlt` and `payments.v1-dlt` (same partitions as the source). The
default error handler retries 3× 1 s apart, then dead-letters; JSON errors and unknown event
types skip the retries. Fulfilment's handler dead-letters a warehouse 4xx at once. The offset of
a dead-lettered record is committed. Spring's headers carry the original topic/partition/offset,
group and exception; Kirana logs `Dead-lettered …`. `POST /system/kafka/dead-letters/{topic}/redrive`
(button in the lab) copies waiting dead letters back to their original topic once per original
record, tracked by the `kirana-dlt-redrive` group's offsets. Costs: a re-driven record reaches
every group of the topic (safe: all consumers are idempotent); a per-group retry topic would be
cleaner. Re-driving before the fix just dead-letters it again.

**D65. Consumers on payments.v1 must know every type; an unknown one is dead-lettered.** (6f)
Found in 6d (an old instance acknowledged `RefundProcessed` as "unknown"). Consumers on
`orders.v1` still ignore types they don't use: that's "not for me", not "unknown". Old versions
can't be fixed after the fact, so the rule stays: deploy consumers before producers.

**D66. Consumer session timeout 10 s (heartbeat 3 s).** (6f) A crashed instance's partitions move
in ~10 s instead of 45 s (measured). Cost: a pause longer than 10 s (GC, debugger) triggers a
rebalance. Static membership (`group.instance.id`) would avoid rebalances on quick restarts;
not used.

**D67. Outbox and inbox are cleaned hourly after 7 days.** (6f) Published `outbox` rows and
`processed_events` rows older than `kirana.messaging.retention` (7d, = Kafka's default
retention, the longest a duplicate can still arrive) are deleted in batches of 5,000.
Unpublished outbox rows are never deleted.

**D68. Consumer lag and dead letters are shown in the Resilience lab.** (6f) From the admin API:
per group, end offset minus committed offset; per dead-letter topic, what the re-drive group
hasn't read yet.

## Stage 7

**D69. Idempotency keys at the API edge: required, on every mutating shopper endpoint.** (Ravi)
`Idempotency-Key` header on `POST /cart/items`, `POST /orders`, `POST /orders/{id}/payment`,
`POST /orders/{id}/cancel`; a request without one gets 400. No optional or compatibility mode:
every client (frontend, scripts, tests, docs) is updated. One key = one user action, reused
only when retrying that action; downstream steps keep using server-made ids (order id, payment
id, event id). Stored in Postgres, in the same transaction as the change; 409 + `Retry-After`
while the first request is still running; 24 h retention. Redis variant only for comparison.
Cost: every caller must generate and keep a key per action.

**D70. Clients retry with the same key only when the outcome is unknown.** (7c) The frontend's
API layer (like a payment SDK) sends a new key per user action and retries that request at most
twice with the same key, after `Retry-After` or 0.4 s / 0.8 s + jitter, on: no response, 409
"Request in progress", 502/503/504. A definite answer is never retried. Screens keep a key until
their action succeeds (checkout attempt; pay / cancel per order), so a user's second click after
a timeout repeats the same action; a 422 drops the key. Every attempt shows in the Requests panel
with its key and "replayed". Scripts send keys. Cost: client code must manage keys.

**D71. Idempotency keys stay in Postgres; the Redis store is a comparison only.** (7d) Measured:
no latency difference on one machine (new key p50 5.68 vs 5.71 ms; replay 1.40 vs 1.51 ms).
Redis can't put the recovery point in the database transaction (a crash between commit and the
Redis write repeats the work), forgets keys on restart or eviction (Kirana's Redis has no
persistence and evicts), and makes cart and checkout depend on Redis: down → 503 (it fails
closed on purpose; failing open would run requests unprotected). Kept behind
`kirana.idempotency.store=redis` for the experiments.

**D72. A dev login with RS256 tokens, checked by one filter (AI Phase 5).** The AI assistant's
first personal-data tool ("my orders") made the forgeable `X-User-Id` a real leak. Kept to what
the AI track needs: `POST /auth/login {userId}` issues an RS256 JWT (Nimbus), `/.well-known/jwks.json`
publishes the public key, and `BearerTokenFilter` verifies algorithm, kid, signature, issuer,
audience and expiry, then overwrites `X-User-Id` with `sub`, so no controller, the rate limiter
nor idempotency changed. RS256, not HS256: the AI service verifies with the public key and can't
mint tokens. Costs: no passwords or roles, no Spring Security, the key lives in memory (restart
signs everyone out), and requests without a token still use `X-User-Id` while
`kirana.auth.allow-user-header=true`.

**D73. Passwords, roles as permission bundles, and the token as the only identity.** (AI Phase 5,
replaces D72's dev login and X-User-Id fallback) `POST /auth/login {email, password}` checks a
bcrypt hash (spring-security-crypto only; an unknown email costs the same bcrypt check, so the
form can't reveal which emails exist). `users.role` is SHOPPER or ADMIN (V10); a role is a bundle of
permissions (`entity.Role`), sent in the token's `scope` claim, and code checks permissions, never
role names: `@RequiresPermission` on controllers (401 no token, 403 missing permission) and
`@CurrentUser` as the only source of the caller's id. X-User-Id is removed; the rush simulator and
scripts sign up and sign in like any client. Sign-up is public and always SHOPPER. The caller is
read from the token alone (no DB read per request), so a role change applies at the next sign-in.
Costs: no Spring Security, no refresh tokens or revocation (1 h lifetime), key in memory.

**D74. Finer permissions and token exchange for the AI service.** (AI Phase 6 M3, closes AI AD26)
`shop` split into `orders:read`, `orders:write`, `cart:read`, `cart:write` (SHOPPER and ADMIN keep the
same effective rights). `POST /auth/token-exchange` lets the AI service, authenticated as a client,
trade the shopper's token for a short-lived one with only the scopes a tool needs, `aud` kirana-api
only and an `act` claim naming the AI service. A chat turn therefore holds only read tokens; a write
token exists for 2 minutes, after the shopper's click, for one action. Rules: narrow only, no chained
exchange, the subject token must have been issued for the client. Costs: one more call per turn (the
exchange), and a client secret to manage.

## Learning tools

**D75. A separate 3-broker Kafka lab with two small scripts.** (Ravi) Partition and consumer-group
experiments run outside the app: `infra/kafka-lab/` (3 KRaft nodes on 19092-19094, Kafka UI on 8086,
no volumes), `producer.py` (keyed messages; prints the partition each one landed on) and
`consumer.py` (prints the partitions it owns and what it reads). Kept deliberately short so they
can be read in a minute. The app's single broker is untouched. The scripts use librdkafka
(`confluent-kafka`) set to the Java client's murmur2 partitioner, so a key lands where the backend
would put it. Cost: 3 more containers while it runs.

## Stages 10–11 (Docker and Kubernetes)

**D76. No Stage 8 (distributed locking).** (Ravi) Learning Docker and Kubernetes comes next.
The problem Stage 8 would have solved (8 `@Scheduled` jobs run on every instance) is handled by
D79 instead of by locks. Cost: distributed locks, lock expiry and lease renewal are not built or
measured (the refund jobs' row lease from Stage 6 is the closest thing).

**D77. The backend stays one app; no Stage 9 split.** (Ravi) The system runs as five deployable
parts: backend (Spring Boot), frontend (static files served by nginx: a deployable, not a
service), kirana-ai (Python: API, ingest worker, catalog consumer), payment-mock and
warehouse-mock (stand-ins for outside companies). "Place order" stays one local transaction
(TX-1). Cost: the problems service boundaries cause (sagas across services, data ownership,
calls between many services) are met only between kirana-ai and the backend.

**D78. Postgres, Kafka, Redis, MinIO and Qdrant stay in docker-compose.** (Ravi) The cluster runs
only our five parts. Compose plays the managed cloud services (RDS, MSK, ElastiCache, S3) that
real teams run outside Kubernetes. Pods reach them over the network. Cost: no hands-on
StatefulSets or PersistentVolumeClaims.

**D79. The backend runs as two Deployments from one image: web and worker.** (Ravi) `backend-web`
serves HTTP and scales to N with the scheduled jobs switched off by config. `backend-worker` runs
the 8 jobs (outbox relay, reconciler, expiry, re-check, refund retry and poll, two cleanups) with
1 replica and `strategy: Recreate`, so two copies never overlap, not even during a deploy. One
relay also keeps one order's events in order (`flows.md` §6). On the Mac, one process does both,
as today. Cost: no jobs run for the ~10–20 s a worker deploy takes; the worker is one pod
(Kubernetes restarts it, but jobs pause while it's down).

**D80. Today's local way of running stays the default.** The backend, frontend and kirana-ai keep
running on the Mac against compose. Containers and the cluster are extra ways to run the same
code: settings come from environment variables whose defaults are today's `localhost` values,
and the app's compose containers start only with a compose profile. Only one copy of the app runs
at a time, because all modes share one Postgres, Kafka and Redis (two copies would run the jobs
twice and split the consumer groups). Local cluster: kind.

**D81. The backend's Kafka listeners run only in `backend-worker`.** (Ravi, B5) The 3 consumers
(payments, refunds, fulfilment) are safe on many pods, since Kafka splits partitions between group
members, but on web pods every scale-up or deploy of web would make Kafka rebalance the groups, and
web pods would do background work while serving users. Web pods set
`spring.kafka.listener.auto-startup=false` (`KAFKA_LISTENERS_ENABLED=false`). Cost: consuming pauses
while the single worker pod restarts, as the jobs do (D79).

**D82. One JWT signing key for every pod, from a Secret.** (Ravi, B5) Each process used to generate
its RSA key at startup, so with several web pods a token from pod A was rejected by pod B (401).
`kirana.auth.signing-key` (`KIRANA_JWT_PRIVATE_KEY`, a PKCS#8 PEM made with `openssl genpkey`) now
supplies the key; the Secret `backend-jwt` holds it, and the PEM file is git-ignored. Unset (the
Mac), a key is generated as before. Sticky sessions were rejected: a token would still die with its
pod. Cost: rotating the key means a new Secret and a restart, which signs everyone out (no key
rotation with two keys yet).

**D83. Kirana becomes the system an RCA agent investigates; Stage 14 comes next.** (Ravi) The
goal after Kubernetes is an AI root-cause-analysis agent that is production-mappable and defensible
in senior/staff interviews. Phase 1 finishes Kirana: B6–B8, then Stage 14 Observability, extended
with CI, alerts, runbooks and an incident lab (K4–K10). Phase 2 builds the agent (`kirana-rca/`),
planned only after Phase 1. Parked: Stage 12 (database scaling), Stage 13 (consistent hashing),
B9 (HPA), B10 (Kustomize): none of them serves the agent. Cost: no sharding or consistent-hashing
experience from this project for now.

**D84. Observability stack: Loki + Alloy, Prometheus, Tempo, Grafana, installed with Helm.** (Ravi)
All in the kind cluster. Logs: Grafana Alloy ships pod logs and Kubernetes events (which the API
server drops after an hour) to Loki. Metrics: plain Prometheus + kube-state-metrics + the apps'
own endpoints (Micrometer), not the full kube-prometheus-stack (~1.5 GB, more than an 8–12 GB
laptop can spare). Traces: OpenTelemetry → Tempo. Rejected: ELK/OpenSearch (heavier; Loki's LogQL
API is simpler for an agent to query), logs-only (no rates, saturation, consumer lag, or memory
trends: whole classes of incidents leave no log line). Every piece maps to a managed equivalent
(Cloud Logging, Managed Prometheus, Cloud Trace). Cost: ~1–1.5 GB more memory; Docker Desktop goes
to 12 GB.

**D85. Probes and resources (K1).** Readiness and liveness use Spring's probe groups and never
check Postgres, Redis or Kafka (a dependency blip would empty the Service or restart every pod at
once); a startup probe allows 2 minutes so slow starts aren't killed. Memory request = limit (768 Mi
web, 1 Gi worker, 128 Mi mocks: no overcommit, OOM only from our own use). CPU: request only, no
limit (a CPU limit throttles the JVM even when cores are idle). Heap `MaxRAMPercentage=55`: ~250 MB
measured outside the heap. Cost: no CPU limit means one busy pod can slow its neighbours on the same
node; dependency failures don't show in pod status (they show in errors and metrics, K7).

**D86. Gateway API with Envoy Gateway; fixed host ports through kind `extraPortMappings`.** (Ravi, K2)
`/` → frontend (nginx, files only), `/api` → backend-web, `/ai` → ai-api, prefixes stripped by the
route (same app code as Vite and compose). Envoy Gateway: the reference implementation, Envoy is the
proxy under most meshes and API gateways, and it exposes metrics for K7. `/ai` sets a 300 s request
timeout (Envoy's default 15 s cut off a measured 22 s time-to-first-token). The Mac reaches the
cluster through fixed ports: localhost:80 → NodePort 30080 (Envoy) and localhost:8090 → NodePort
30090 (payment-mock's checkout page, which the browser loads). cloud-provider-kind was tried first:
on macOS it publishes a LoadBalancer on a random host port that changed on every Docker restart
(three in one session), which broke the shop URL and payment's fixed `checkout-url`. Cost: NodePort
instead of a cloud-style LoadBalancer; changing ports means recreating the cluster (`up.sh --reset`).

**D87. Backend CI/CD: GitHub Actions → GHCR by git SHA, deployed by hand with a recorded cause.** (Ravi, K3)
Every push that changes `backend/` runs `mvn verify` (Testcontainers on the runner) and, if green,
pushes `ghcr.io/ravikant06/kirana-backend:<full sha>` for linux/amd64 and linux/arm64 (kind on Apple
Silicon). Tags are never moved; no `:latest`. The package is public (the repo is), so kind pulls with
no secret. CI never touches the cluster: `infra/k8s/deploy.sh <sha>` sets image + change-cause in one
patch; `deploy.sh undo` records the rollback. Only the backend is built in CI (Ravi); frontend and
kirana-ai stay local `:dev` images. SIGTERM exits 0 after Spring's graceful shutdown, so a normal
deploy ends pods `Completed`, not `Error 143` (noise to anyone reading pod status). Schema changes
during a rolling update must be additive (expand/contract): old pods run against the new schema, and
a rollback runs old code against it too. Cost: deploys are manual (no GitOps); the image↔commit link
holds only for the backend.

**D88. Steady traffic from one in-cluster pod, tuned by a ConfigMap.** (K4) `infra/traffic/traffic.py`
(stdlib Python, namespace `external`) runs shopper sessions with Poisson arrivals: browse / abandon a
cart / buy (pay: success, declined, walk away) / AI chat. 20 shopper accounts, each in one session
at a time (the per-shopper rate limits, D43). It calls the backend's Service, not the Gateway, and
does the checkout page's call on payment-mock itself. A restocker keeps stock above 20. The rate and
mix live in a mounted ConfigMap re-read on change (picked up in 7–42 s, no restart). Chat defaults to
0: each one is a paid Gemini call. Rejected: k6/Locust (another tool and image for a load that a
100-line script covers; the payment flow needs custom steps anyway). Cost: one generator pod is one
client source (no geographic or device variety); load is shaped by hand, not replayed from real traffic.

**D89. Logs: ECS JSON with OpenTelemetry trace ids, carried through the outbox.** (Ravi, K5)
Backend: Micrometer Tracing with the OTel bridge (W3C `traceparent`), Kafka template and listener
observation, sampling 1.0, no exporter until K8. The outbox stores the writing request's
`traceparent` (V11) and the relay sends inside it, so web → relay → consumer share one trace id;
`order.id` is in the log context for `/orders/{id}`, new orders, the relay and orders/payments
records. kirana-ai (Ravi: now, not later): the same ECS fields from its own formatter, FastAPI and
httpx instrumentation, `traceparent` continued from Kafka headers. JSON only where an env var asks
(cluster, compose); the Mac keeps text (D80). Hibernate SQL logging off in the cluster. Rejected: an
own correlation id (K8 would replace it), Logstash's flat format (not a standard; Python would copy
it by hand). Found: Boot drops trace propagation when tracing export is disabled; the JVM prints
`JAVA_TOOL_OPTIONS` on stderr (now `JAVA_OPTS`); librdkafka prints outside Python logging; web needs
a 5 s preStop so kube-proxy stops routing before Tomcat stops accepting (2 refused connections from
the traffic pod during a rollout; 0 of 101,482 after). Cost: every line pays the JSON and MDC
overhead; trace ids exist only where code passes them (a new async hop needs the same care).

**D90. Logs pipeline: Alloy (DaemonSet + 1 events pod) → Loki single binary on a volume → Grafana at /grafana.** (Ravi, K6)
Alloy on every node (control plane included) tails `/var/log/pods`, labels each line with namespace,
pod, container, app, component, node, plus `level` and `service_name` from our ECS JSON; `trace_id` and
`order_id` go into structured metadata (filterable, never labels: unbounded values would explode the
index). One more Alloy (1 replica) ships Kubernetes events, which the API server deletes after an
hour. Loki: single binary, filesystem on a PersistentVolume, 7-day retention, ingestion 16 MB/s
(the 4 MB/s default dropped 36,998 lines when Alloy first caught up). Grafana: grafana-community
chart (the grafana/ one is deprecated), Loki data source as a file, behind the Gateway at /grafana.
Containers log to stdout only (`KIRANA_LOG_FILE=""`). Rejected: MinIO as Loki's store (production-
like, but one more dependency for the log store), one Alloy reading through the API server (doesn't
scale), Grafana on its own port (needs a cluster recreate). Cost: one Loki pod, so restarting it
loses nothing on disk but returns partial query results while it replays its WAL (seen); single-
node storage, no HA.

**D91. Metrics: Prometheus + kube-state-metrics + kafka-exporter, a dashboard as code, actuator off the public port.** (Ravi, K7)
prometheus-community/prometheus (scrape every 15 s, 7 days, 5 Gi; alertmanager, pushgateway and
node-exporter off), its kube-state-metrics, and the chart's default jobs: annotated pods and Services,
kubelet cAdvisor, API server. The backend publishes `/actuator/prometheus` (HTTP latency histograms
per endpoint with SLO buckets, `application` tag, resilience4j breaker/retry/bulkhead state, outbox
backlog and oldest age, cache outcomes, Hikari, JVM, Kafka listeners). Kafka lag from kafka-exporter
(Ravi), not the app: it must keep reporting when the consumer is down; for the same reason every
backend pod reports the outbox gauge, not only the worker that runs the relay. One "Kirana overview"
dashboard generated from `build_overview.py` (Ravi: own, as code, not community imports), loaded by
Grafana's sidecar from a ConfigMap. In the cluster, actuator moves to port 8081 (probes, scraping);
the Service and Gateway expose only 8080, so `/api/actuator/*` is no longer public (it was).
`deploy.sh` now applies `backend.yaml` rendered with the SHA image, so manifest and image ship in one
rollout. Rejected: kube-prometheus-stack (D84), a lag gauge in the backend, community dashboards.
Cost: breakers are per pod (the dashboard sums them); no kirana-ai metrics yet; no node metrics.

**D92. Tracing: OpenTelemetry → Alloy collector → Tempo; Envoy starts the trace; SQL spans from a library.** (Ravi, K8)
Tempo single binary (grafana-community chart), local files on a 5 Gi PV, 7 days, like Loki. Apps and
Envoy send OTLP to `alloy-traces` (Ravi: via a collector, not straight to Tempo): apps know only the
collector; it adds pod/deployment/node, batches, buffers through a Tempo restart, and is where tail
sampling would go. Envoy Gateway traces every request (Ravi: yes), so time at the front door and
Envoy's own 503s are in traces. SQL spans from `datasource-micrometer` 2.2.1 (Ravi: the library, not
the OpenTelemetry Java agent, which would replace the K5 Micrometer setup): connection and query
spans, no parameter values. Outgoing `HttpClient` calls wrapped with Micrometer (`TracedHttpClients`):
span named by host, `traceparent` sent. kirana-ai: OTLP exporter, one span per LLM and embedding call
(`gen_ai.*`). Sampling stays 100%. Not traced: the relay's idle poll and SQL outside any work
(`TracingConfig`). Grafana links logs ↔ traces (trace_id) and metrics → traces (Prometheus exemplars).
Rejected: export straight to Tempo, the Java agent, Tempo's metrics generator (service graph) for now.
Cost: two more pods; every request's spans stored (fine at this volume, not at scale: head or tail
sampling then); the payment and warehouse mocks aren't instrumented, so traces end at their door.

**D93. K9-lite: alert rules without notifications, a runbook per alert, a service catalog. No webhook, no SLOs.** (Ravi, K9)
The RCA agent is started by a person (Slack, CLI, MCP), never by an alert (Ravi), so nothing has to
push alerts anywhere: no Alertmanager, no webhook. Alert rules are kept anyway (Claude's push, Ravi
agreed): 12 Prometheus rules (`alert-rules.yaml`, a second values file) that define "broken" in
numbers, so a person or the agent reads `ALERTS{alertstate="firing"}` as the first evidence instead
of guessing what normal is. Each alert has `severity` (page/ticket), `service` (a catalog name) and
`runbook` (a path in `docs/runbooks/`). Thresholds sit well above the K4 baseline, with `for:`
windows against blips. Runbooks: one page per alert, same shape (means, users feel, check with exact
queries, causes → fix). Service catalog: `docs/service-catalog.yaml`, every Deployment plus the
compose infrastructure and Gemini, with dependencies (how used, what happens when down), owner,
signals (Loki/Prometheus/Tempo selectors) and alerts; `k9.sh` fails if it drifts from the cluster.
Rejected: Alertmanager + webhook (no consumer), SLO burn-rate alerting (the most complex part,
unused by the agent), Backstage (a YAML file is enough for one team). Cost: nobody is told when
something breaks; someone has to look or ask. Adding a webhook later is Alertmanager + one receiver.

**D94. Incident lab: 15 incidents with machine-checked answer keys; postgres-exporter; a planted latent bug.** (Ravi, K10)
`infra/k8s/incidents/`: one folder per incident (inject.sh, restore.sh, ground-truth.yaml) and
`lab.sh` (list, inject, verify, restore). Ravi's list: the 9 of PROBLEM.md plus DB down, DB high
CPU, a latent bug set off by data, and three kirana-ai failures (Qdrant down, a wrong Gemini key, a
missing Python package). Each answer key has the question a person would ask, the root cause
(catalog component + category), the evidence a correct answer cites, each with a `check` command
that proves it is visible, wrong answers, and the fix to propose; `validate.sh` runs every incident
and records how long each piece of evidence took to appear. Faults are injected the way they happen:
a mode, a scale, a stopped container, a Job that loads Redis or Postgres (noisy neighbour), a
ConfigMap / Secret / resource change with a change-cause, a commit on a branch deployed by SHA
(`incident/bad-deploy`, CI with tests skipped; `incident/ai-broken-package`, kirana-ai image tagged by
SHA), a record from the Kafka CLI. Restores undo exactly that (saved revisions, files from git). Two
supporting changes: postgres-exporter (Ravi: Postgres' own evidence, with pg_stat_statements via
migration V12), and compose Postgres limited to 2 CPUs (a small managed instance; otherwise a heavy
query takes the kind nodes' CPUs too). The latent bug is planted in main on purpose:
`PackSize.unitPrice` parses the pack size with `Integer.parseInt`, so a name like "(1.5 kg)" throws;
no current product has one, the lab's import adds one. Rejected: Toxiproxy permanently in the Redis
path (a Job loading Redis needs no infra change), the API for the latent-bug product (creating it
calls the buggy code and rolls back). Cost: real buggy code in main (documented here and in the
lab, not in the code: the agent must not read this file when evaluated, see the lab README); the
lab takes 3-4 hours to validate end to end.

## Parked

- Inventory reservation (on hand vs reserved) for async payment and flash sales, Stages 6–7.
- Category hierarchy, only if a feature needs it.
- Stale `PENDING` image cleanup job (was Stage 8; it would be one more worker job, D79).
- Stage 12 (database scaling), Stage 13 (consistent hashing), B9 (HPA), B10 (Kustomize) (D83).
