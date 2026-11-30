# Debug queries: looking inside Kirana's tables

Read-only queries for following a flow (cart → order → payment → shipment) in the database while
the app runs. Everything here is a `SELECT`; nothing changes data. Table and column meanings are in
the migrations (`backend/src/main/resources/db/migration/`), and the flows that write them are in
[flows.md](flows.md).

## Connect

Postgres runs in Docker (`infra/docker-compose.yml`, project `kirana`), so the container is
`kirana-postgres-1`. Database, user and password are all `kirana`.

```bash
# Interactive psql inside the container (recommended: \set variables below work here)
docker exec -it kirana-postgres-1 psql -U kirana -d kirana

# One query from your shell
docker exec kirana-postgres-1 psql -U kirana -d kirana -c "select id, status from orders order by id desc limit 5"

# Run a file of queries (variables work here too)
docker exec -i kirana-postgres-1 psql -U kirana -d kirana < my-queries.sql
```

From a GUI (DBeaver, IntelliJ): `localhost:5432`, database `kirana`, user `kirana`, password `kirana`.

### psql habits that help

```sql
\x auto              -- wide rows print vertically when they don't fit
\pset null '∅'       -- show NULL visibly (NULL vs empty string matters: payment_id, shipment_id …)
\timing on           -- show how long each query took
\dt                  -- list tables      \d orders   -- columns, indexes, constraints of one table
\set uid 2           -- pick a user once; queries below use :uid
\set oid 252         -- pick an order once; queries below use :oid
```

Find the ids to use:

```sql
SELECT id, name, email, role FROM users ORDER BY id;
SELECT id, user_id, status, total, created_at FROM orders ORDER BY id DESC LIMIT 10;
```

IDs jump in steps of 50 (sequences use `INCREMENT BY 50`, so Hibernate takes 50 ids at a time).
Gaps are normal.

---

## 1. Users and products

```sql
-- One user, by email (case-insensitive, like the unique index)
SELECT id, name, email, role, created_at FROM users WHERE lower(email) = lower('aarav.sharma@example.com');

-- Live products with their stock (deleted products have deleted_at set)
SELECT p.id, p.name, p.price, i.quantity AS stock, p.version
FROM products p LEFT JOIN inventory i ON i.product_id = p.id
WHERE p.deleted_at IS NULL
ORDER BY p.id;

-- Low or zero stock
SELECT p.id, p.name, i.quantity FROM inventory i JOIN products p ON p.id = i.product_id
WHERE i.quantity <= 5 ORDER BY i.quantity;
```

`products.version` is the optimistic-locking counter (R3). It goes up by one on every product update.

## 2. Cart

```sql
-- A user's cart, line by line, with current prices (the cart stores no price)
SELECT c.id AS cart_id, ci.product_id, p.name, ci.quantity, p.price,
       ci.quantity * p.price AS line_total, p.deleted_at IS NOT NULL AS product_deleted,
       ci.updated_at
FROM carts c
JOIN cart_items ci ON ci.cart_id = c.id
JOIN products p    ON p.id = ci.product_id
WHERE c.user_id = :uid
ORDER BY ci.created_at;

-- Cart total, the way the API computes it (deleted products are left out)
SELECT c.user_id, count(*) AS lines, sum(ci.quantity) AS units, sum(ci.quantity * p.price) AS total
FROM carts c JOIN cart_items ci ON ci.cart_id = c.id JOIN products p ON p.id = ci.product_id
WHERE c.user_id = :uid AND p.deleted_at IS NULL
GROUP BY c.user_id;

-- Every non-empty cart
SELECT c.user_id, u.email, count(ci.id) AS lines, sum(ci.quantity) AS units
FROM carts c JOIN users u ON u.id = c.user_id JOIN cart_items ci ON ci.cart_id = c.id
GROUP BY c.user_id, u.email ORDER BY units DESC;
```

Expect: one `carts` row per user, created on the first "Add" and never deleted. Checkout deletes
the `cart_items` rows, not the cart (D4). A user who has never added anything has no `carts` row.

## 3. Orders

```sql
-- A user's orders, newest first, with where each one is in its life
SELECT id, status, total, payment_provider, gateway_order_id, payment_id,
       payment_due_at, paid_at, closed_reason, shipment_id, late_payment_id, created_at
FROM orders WHERE user_id = :uid ORDER BY id DESC;

-- One order and its lines (prices are the snapshot taken at checkout)
SELECT o.id, o.status, o.total, oi.product_id, oi.product_name, oi.unit_price, oi.quantity, oi.line_total
FROM orders o JOIN order_items oi ON oi.order_id = o.id
WHERE o.id = :oid ORDER BY oi.product_id;

-- How many orders are in each state
SELECT status, count(*), sum(total) FROM orders GROUP BY status ORDER BY status;

-- Waiting for payment: the expiry job will close these after payment_due_at
SELECT id, user_id, total, gateway_order_id, payment_due_at,
       payment_due_at - now() AS time_left
FROM orders WHERE status = 'CREATED' ORDER BY payment_due_at;

-- Paid but not yet sent to the warehouse (fulfilment consumer behind, or the warehouse down)
SELECT id, user_id, paid_at, now() - paid_at AS waiting
FROM orders WHERE status = 'PAID' AND shipment_id IS NULL ORDER BY paid_at;

-- Closed orders that received money anyway (they need a refund, section 6)
SELECT id, status, closed_reason, late_payment_id, updated_at
FROM orders WHERE late_payment_id IS NOT NULL ORDER BY id DESC;
```

Reading an order's columns as a timeline:

| Column set | Meaning | Written by |
|---|---|---|
| `status = CREATED`, `payment_due_at` | placed, stock held, 10-minute payment window | `OrderService.placeInDb` |
| `gateway_order_id`, `payment_provider` | a payment session was opened at the gateway | `CheckoutSaga.request` |
| `status = PAID`, `payment_id`, `paid_at` | money captured and confirmed | `CheckoutSaga.applyPayment` |
| `shipment_id`, `sent_to_warehouse_at` | the warehouse accepted it | `FulfilmentService.send` |
| `status = CANCELLED / FAILED`, `closed_reason` | cancelled by the shopper / expired unpaid; stock returned | `CheckoutSaga.cancel` / `expire` |
| `late_payment_id` | paid after it was closed: a refund follows | `applyPayment` |

### Check the invariants

Each of these should return **no rows**. A row means a bug (or a test that broke something on purpose).

```sql
-- Order total must equal the sum of its lines
SELECT o.id, o.total, sum(oi.line_total) AS lines_total
FROM orders o JOIN order_items oi ON oi.order_id = o.id
GROUP BY o.id, o.total HAVING abs(o.total - sum(oi.line_total)) > 0.001;

-- PAID orders must have a payment id; CREATED orders must not
SELECT id, status, payment_id FROM orders
WHERE (status = 'PAID' AND payment_id IS NULL) OR (status = 'CREATED' AND payment_id IS NOT NULL);

-- A shipment only for a PAID order
SELECT id, status, shipment_id FROM orders WHERE shipment_id IS NOT NULL AND status <> 'PAID';

-- Two orders sharing one gateway order (the UNIQUE constraint should make this impossible)
SELECT gateway_order_id, count(*) FROM orders WHERE gateway_order_id IS NOT NULL
GROUP BY gateway_order_id HAVING count(*) > 1;
```

## 4. Stock (inventory)

Stock is taken when an order is **placed** (not when it's paid) and returned when an order is
cancelled or expires. So at any moment, the units held by `CREATED` orders are "reserved":

```sql
-- For each product: stock on the shelf, units held by unpaid orders, units sold (paid)
SELECT p.id, p.name, i.quantity AS on_shelf,
       coalesce(sum(oi.quantity) FILTER (WHERE o.status = 'CREATED'), 0) AS held_by_unpaid,
       coalesce(sum(oi.quantity) FILTER (WHERE o.status = 'PAID'), 0)    AS sold
FROM products p
JOIN inventory i         ON i.product_id = p.id
LEFT JOIN order_items oi ON oi.product_id = p.id
LEFT JOIN orders o       ON o.id = oi.order_id
GROUP BY p.id, p.name, i.quantity
ORDER BY p.id;

-- When stock last changed, per product
SELECT product_id, quantity, updated_at FROM inventory ORDER BY updated_at DESC LIMIT 10;
```

## 5. Idempotency keys (Stage 7)

One row per `Idempotency-Key` a client sent on `POST /cart/items`, `POST /orders`,
`POST /orders/{id}/payment` and `POST /orders/{id}/cancel`. Kept 24 hours.

```sql
-- A user's recent keys: what each request was, how far it got, what was answered
SELECT idempotency_key, endpoint, status, recovery_point, resource_id,
       locked_until, response_status, created_at, completed_at
FROM idempotency_keys WHERE user_id = :uid ORDER BY created_at DESC LIMIT 20;

-- The stored answer that a retry with this key will replay
SELECT response_status, response_location, response_body
FROM idempotency_keys WHERE user_id = :uid AND idempotency_key = 'paste-the-key-here';

-- Stuck or interrupted: IN_PROGRESS rows. Lock in the future = still running;
-- lock in the past = the attempt died, and the next retry resumes from recovery_point
SELECT user_id, idempotency_key, endpoint, recovery_point, resource_id,
       locked_until, locked_until < now() AS lock_expired
FROM idempotency_keys WHERE status = 'IN_PROGRESS' ORDER BY created_at DESC;
```

| What you see | Meaning |
|---|---|
| `COMPLETED` + `response_status` | done; a retry gets this response back |
| `IN_PROGRESS`, `locked_until` in the future | first attempt still running; a retry gets 409 |
| `IN_PROGRESS`, `locked_until` past, `recovery_point` set | the attempt crashed after committing work; a retry resumes |
| no row for a key you sent | the request failed before committing anything (key deleted), or it's older than 24 h |

The client generates the key, so to find yours, look in the frontend's Requests panel (each
request shows its `Idempotency-Key`), or take the latest row for the user.

## 6. Events: outbox, Kafka, consumers (Stage 6)

```sql
-- Latest events written, and whether the relay has sent them to Kafka yet
SELECT id, event_type, topic, message_key, created_at, published_at, attempts, last_error
FROM outbox ORDER BY id DESC LIMIT 20;

-- All events for one order (message_key is the order id), in order
SELECT id, event_type, topic, created_at, published_at
FROM outbox WHERE message_key = :'oid' ORDER BY id;

-- Not yet published: should stay near zero while the app and Kafka are up
SELECT count(*) AS waiting, min(created_at) AS oldest FROM outbox WHERE published_at IS NULL;

-- The payload of one event (JSON)
SELECT event_type, payload FROM outbox WHERE id = 1234;

-- Which consumers have handled an event (the inbox: a redelivered event is skipped)
SELECT consumer, count(*) AS events, max(processed_at) AS last
FROM processed_events GROUP BY consumer ORDER BY consumer;

-- Did each consumer see the events of this order?
SELECT o.event_type, pe.consumer, pe.processed_at
FROM outbox o LEFT JOIN processed_events pe ON pe.event_id = o.event_id
WHERE o.message_key = :'oid' ORDER BY o.id, pe.consumer;
```

`OrderPlaced` and `OrderPaid` usually show `published_at` within half a second of `created_at`.
Only two consumers write `processed_events`: `kirana-payments` (every `payments.v1` event) and
`kirana-refunds` (only `PaymentAfterClose`). `kirana-fulfilment` has no inbox row: it de-duplicates
with `shipment_id IS NULL` on the order instead, so check `orders.shipment_id` for it. Old rows
(over 7 days) are deleted hourly.

## 7. Refunds (late payments)

```sql
SELECT id, order_id, payment_id, amount, status, gateway_refund_id, attempts, last_error,
       claimed_until, created_at, processed_at
FROM refunds ORDER BY id DESC LIMIT 10;

-- Open refunds (still being worked on by RefundListener / RefundJobs)
SELECT id, order_id, status, attempts, last_error, claimed_until
FROM refunds WHERE status IN ('REQUESTED', 'PENDING');
```

## 8. One order, end to end

Set `\set oid <order id>` and `\set uid <its user>` first. Run these in order to follow an order
through the whole flow:

```sql
-- 1. The order and where it is now
SELECT id, user_id, status, total, gateway_order_id, payment_id, paid_at, shipment_id,
       closed_reason, late_payment_id, created_at, updated_at
FROM orders WHERE id = :oid;

-- 2. What was bought, at what price
SELECT product_name, unit_price, quantity, line_total FROM order_items WHERE order_id = :oid;

-- 3. The checkout request that created it (resource_id = order id for POST /orders)
SELECT idempotency_key, endpoint, status, recovery_point, response_status, created_at
FROM idempotency_keys WHERE user_id = :uid AND ((endpoint = 'POST /orders' AND resource_id = :oid) OR endpoint LIKE '%/orders/' || :oid || '/%');

-- 4. Its events and when each was published
SELECT event_type, created_at, published_at FROM outbox WHERE message_key = :'oid' ORDER BY id;

-- 5. A refund, if it was paid after closing
SELECT status, amount, gateway_refund_id, processed_at FROM refunds WHERE order_id = :oid;
```

A normal paid order shows: `status = PAID`, `payment_id` and `shipment_id` set; one
`POST /orders` key, `COMPLETED` with `recovery_point = order_created`; events `OrderPlaced` then
`OrderPaid`, both published; no refund.

## 9. While something is happening: locks and running queries

Useful while an experiment is running (two tabs checking out, a slow request):

```sql
-- What every connection is doing right now
SELECT pid, state, now() - xact_start AS in_transaction_for, wait_event_type, left(query, 80) AS query
FROM pg_stat_activity WHERE datname = 'kirana' AND pid <> pg_backend_pid()
ORDER BY xact_start NULLS LAST;

-- Who is waiting on whom (a blocked UPDATE on inventory or orders shows up here)
SELECT blocked.pid AS waiting_pid, left(blocked.query, 60) AS waiting_query,
       blocking.pid AS holding_pid, left(blocking.query, 60) AS holding_query
FROM pg_stat_activity blocked
JOIN pg_stat_activity blocking ON blocking.pid = ANY (pg_blocking_pids(blocked.pid))
WHERE blocked.datname = 'kirana';

-- Slowest queries since the stats were last reset (pg_stat_statements, Stage 2)
SELECT calls, round(mean_exec_time::numeric, 2) AS mean_ms, left(query, 80) AS query
FROM pg_stat_statements ORDER BY mean_exec_time DESC LIMIT 10;
```

`state = 'idle in transaction'` for long means a transaction was opened and left open: worth
investigating. `pg_stat_statements` needs the extension created once (see `infra/seed/README.md`).

The AI service's tables live in a separate schema, `ai` (`\dt ai.*`); they're outside this flow.
