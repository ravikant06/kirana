# Engineering concepts learned

1. **Snapshotting values on order lines.** An order records what was true at
   purchase time (price, name), so it must not reference data that can change later.
2. **Header–detail modeling.** Facts about a whole record go in one table; per-line
   facts go in another. Tables with the same columns can mean different things, so
   model by lifecycle and meaning, not by shape.
3. **Client-side validation is for user experience, not enforcement.** When the
   backend never sees the bytes, the storage layer has to enforce the rules.
4. **The transaction is the unit of rollback.** Inside one `@Transactional` method, an
   unchecked exception undoes every write made so far. Without it, each repository call
   runs and commits in its own small transaction, so a failure halfway leaves the earlier
   writes in place. Entities loaded outside a transaction are detached: changing them
   (like `cart.clear()`) silently writes nothing.
5. **Rollback rules.** `@Transactional` rolls back by default only on unchecked exceptions
   (`RuntimeException`, `Error`). A checked exception commits the partial work unless
   `rollbackFor` says otherwise.
6. **Proxies and self-invocation.** `@Transactional` works through a Spring proxy. A call
   through `this.` skips the proxy, so no transaction starts.
7. **Lazy loading and open-in-view.** Lazy collections need an open session. With
   open-in-view off, map to DTOs inside the transaction, or fetch what you need up front.
8. **N+1 queries.** One query for N parents plus one per parent for children. Fix with
   `JOIN FETCH` or an entity graph; for paged results, use batch fetching or two queries.
9. **Isolation levels in Postgres.** MVCC: READ COMMITTED takes a fresh snapshot per
   statement, REPEATABLE READ one per transaction. Postgres never allows dirty reads,
   and its REPEATABLE READ also prevents phantoms. Lost updates are silent at READ
   COMMITTED and become serialization errors (retry needed) at REPEATABLE READ.
10. **The persistence context is an identity map.** One Java object per row per
   transaction, keyed by entity type and id. `find` answers from it without SQL; entity
   queries send SQL but keep the existing object; scalar queries and `refresh` see new data.
11. **Composite and partial indexes.** Column order matters: equality column first, then
   the sort columns. A partial index (`WHERE deleted_at IS NULL`) holds only the rows the
   query can return. An index does not help a query that must read most of the table.
12. **Keep slow I/O out of transactions.** A transaction holds a pooled connection for its
   whole duration; a slow network call inside it can exhaust the pool and fail unrelated
   requests. Short transactions plus a fail-fast pool timeout contain the damage.
13. **Atomic conditional update.** Put the rule in the WHERE and compute from the current
   value (`quantity = quantity - :q WHERE quantity >= :q`). A second writer waits for the
   row lock, then Postgres re-checks the WHERE on the newest row; 0 rows = rule failed.
   Correct across instances, no retries; a hot row still serialises writers.
14. **Optimistic vs pessimistic.** Optimistic (`@Version`) detects conflicts at write time
   and needs a retry or a 409; it is the only tool when the conflict spans requests (a
   stale form), and collapses under contention (~N²/2 attempts). Pessimistic
   (`FOR UPDATE`) makes others wait, holding connections; use it for short read-then-decide
   work, with timeouts. JVM locks never protect shared database state.
15. **Lock ordering and lock duration.** Lock rows in one global order (product id) to avoid
   deadlocks, and take locks as late as possible: a row lock lasts until commit.
16. **Cache-aside and invalidation.** Read cache, else load and store. Evict after commit,
   not before, or a concurrent reader re-caches the old row. TTL is the safety net. Cache
   what changes rarely; read fast-changing values (stock) fresh; never cache what expires
   sooner than the entry (signed URLs).
17. **Stampede and penetration.** Stampede: a hot key expires and every request rebuilds it
   at once; fix with single-flight locks and TTL jitter. Penetration: requests for keys
   that never exist always miss; fix with negative caching or a Bloom filter.
18. **Rate-limit algorithms.** Fixed window is cheap but allows 2x bursts at the boundary;
   sliding window log is exact but stores every request; token bucket allows a bounded
   burst then a steady rate with two numbers per key. Do it atomically (Lua) in Redis.
19. **Gate in front of the database.** Decide winners in Redis (atomic Lua), let the
   database confirm them with its own guard, compensate when the database refuses, and
   make the gate only ever stricter than the source of truth. Fail open when it is down.
20. **Saga and compensation.** A business operation across systems that cannot share one
   transaction becomes steps, each with an undo. Make every step idempotent (conditional
   state transitions), so retries and duplicate events are harmless, and let only the step
   that wins the transition run its side effects.
21. **Unknown is not failed.** A timeout does not tell you whether the other side acted.
   Record the uncertainty, reconcile with the source of truth later, and handle the
   late surprise (paid after cancel → refund). Never trust a client's "success" without a
   signature the server can verify.
22. **Timeouts, retries, backoff and jitter.** Every remote call needs a timeout chosen from
   the dependency's real latency. Retry only idempotent calls, a few times, with exponential
   backoff plus jitter so clients do not retry in lockstep; retries sit outside the breaker.
23. **Circuit breaker.** Closed → open when recent calls fail or are slow → half-open trials →
   closed. Open means failing in microseconds instead of waiting, which saves threads and
   gives the dependency room to recover. Slow counts as failure.
24. **Bulkhead and graceful degradation.** Cap the resources one feature can take so its
   trouble cannot sink the others, and decide per page what still works when each
   dependency is down.
25. **Webhooks (push) vs polling (pull), and using both.** The gateway pushes events even when
   the shopper's tab is closed; senders retry until they get a 2xx, so a webhook is
   at-least-once and must be verified (HMAC over the raw body) and de-duplicated (by the
   sender's event id). Answer 2xx only after the event is durable. Keep polling as the safety
   net for webhooks that never arrive.
26. **Idempotent consumers: three layers.** De-dupe at the door (unique event id), in the
   consumer (an inbox table written in the same transaction as the work, offset committed
   after), and in the state change itself (conditional updates). The last one alone is enough
   when the effect is naturally idempotent; the inbox covers effects that are not.
27. **Consumer groups own partitions.** A crashed consumer still owns its partitions until the
   broker's session timeout (45 s by default) expires; only then does a rebalance hand them to
   someone else. Events are not lost meanwhile, only late.
28. **Calling a non-idempotent API from an at-least-once system.** Record the intent first (a
   row with a unique business key), acknowledge, then act. Before acting, claim a lease so only
   one worker acts at a time, and ask the other side whether it already happened (a timeout
   doesn't mean it failed). Never retry the action blindly; retry "ask, then act".
29. **A new consumer group replays the log.** It starts from the oldest record, so a consumer
   added later still sees every past event, which is how the refund consumer refunded late
   payments from before it existed. Kafka is a log, not a queue.
30. **Mixed versions in one consumer group.** During a rolling deploy, old instances own some
   partitions and acknowledge event types they don't know; those events are lost to the group.
   Deploy consumers before the producers of new event types, and keep a polling safety net.
31. **The dual write, seen live.** Calling another system right after your commit couples your
   latency to theirs (verify took 2 s), loses the call on any failure (nothing retries), and
   can leave the two systems disagreeing (the warehouse shipped, Kirana didn't know). An event
   in the outbox, consumed with retries against an idempotent API, fixes all three, and a new
   consumer group can even replay history to repair what the naive version lost.
32. **Blocking retry vs record-and-retry-later.** If the dependency's failure hits every message
   alike and the call is idempotent, retry the same record and let the partition wait (lag is
   the signal). If failures are per message, or the call isn't idempotent, record the intent,
   move on, and retry from a job. Never retry an error that can't succeed (4xx): that's a
   poison message.
33. **Dead-letter topics.** A record that can't be processed is moved aside with its error, so
   the partition keeps flowing and nothing is lost. Retry only what can succeed (timeouts),
   dead-letter at once what can't (bad JSON, unknown type, 4xx). Re-drive after the fix, and
   remember that a re-driven record is a new delivery to every consumer of that topic.
34. **Lag is the health signal of a consumer.** End offset minus committed offset: growing lag
   means the consumer is slower than the producer, stuck on a record, or down.
35. **Session timeout is the failure-detection trade-off.** Shorter means faster takeover after
   a crash, but more false rebalances on pauses. A graceful shutdown leaves the group at once.
36. **Outboxes and inboxes need retention.** Keep inbox rows as long as a duplicate can still
   arrive (the log's retention), published outbox rows as long as they help debugging.
37. **Idempotency vs an idempotency key.** Idempotency is a property (twice = once). A key is one
   way to get it when the request itself carries no identity: the client names the action, the
   server stores "key → response" and replays it. Internal flows get the same property from ids
   they already have (event id, payment id, order id) and conditional updates.
38. **The IETF Idempotency-Key rules.** Missing key 400; same key + same request finished →
   replay; still running → 409 + Retry-After; same key + different request → 422. Clients make a
   new key per action, reuse it only to retry, and retry only when the outcome is unknown.
39. **Recovery points (atomic phases).** Storing the response after the work leaves a crash
   window. Write "I got this far" in the same transaction as each step's work; a retry whose
   first attempt died resumes from there instead of repeating it.
40. **Exactly-once effect = at-least-once delivery + idempotent effect.** Kafka's idempotent
   producer and transactions only cover Kafka-to-Kafka. When the effect is in a database or
   another service, make the effect idempotent. And keep the idempotency record where the effect
   is (same transaction), which is why the keys stay in Postgres, not Redis.

Stages 10–11 (Docker and Kubernetes):

41. **Image vs container.** An image is a read-only template built in layers; a container is a
   running instance with a thin writable layer on top. Delete the container and its writes are
   gone; data that must survive lives in a volume.
42. **Multi-stage builds and layer caching.** Build in a fat image (Maven, Node), copy only the
   result into a small runtime image. Copy the dependency list before the source so a code change
   doesn't re-download dependencies. Secrets never go into an image (`.dockerignore`, runtime env).
43. **"localhost" inside a container.** It means the container itself. Containers find each other
   by service name (compose DNS, Kubernetes DNS); one thing can need two addresses (MinIO for the
   backend vs the browser, Kafka's per-listener advertised addresses).
44. **Desired state and controllers.** You declare what you want (3 replicas); controllers loop,
   compare with reality, and fix the difference. A bare Pod has no controller, so nothing brings
   it back; a Deployment → ReplicaSet does. Pods are replaced, never repaired.
45. **Labels and selectors.** Deployments and Services find pods by label, not by name. A selector
   typo gives a Service with no endpoints while every pod looks healthy.
46. **Service.** A stable name and virtual IP in front of a changing set of pod IPs, spreading
   connections across them. Spreading is what breaks in-memory state: only stateless pods scale.
   ExternalName is just a DNS alias (it can't remap ports).
47. **ConfigMap and Secret.** One image, config plugged in per environment. A Secret is base64,
   not encrypted; access control (RBAC) and keeping it out of git protect it. Env vars are read at
   container start, so a change needs a restart.
48. **Web/worker split.** Scaling a process that also runs scheduled jobs multiplies the jobs.
   Split by role, same image, switches by config; the worker runs at 1 with `Recreate` so two never
   overlap (cost: no jobs while it restarts or crash-loops).
49. **Shared signing key.** Per-process keys break the moment there are two replicas behind a load
   balancer (401 on the other pod). The key moves to a Secret every pod reads.
50. **Startup, readiness, liveness.** Startup: "finished starting?" (protects slow starts).
   Readiness: "may it get traffic now?" (failing removes it from the Service, no restart).
   Liveness: "stuck beyond repair?" (failing restarts it). Without readiness, a new pod gets
   traffic before the app listens: 954 of 10,835 requests failed while web scaled 1 → 3; with it, 0.
51. **Probes must not check dependencies.** If Postgres blips and every pod's probe fails together,
   readiness empties the Service and liveness restarts everything: a short dependency outage
   becomes a full outage that restarts can't fix.
52. **Requests, limits, QoS.** Requests decide placement; the memory limit is a hard wall (exceed it
   → OOMKilled, exit 137); a CPU limit only throttles. Memory request = limit avoids overcommit;
   no CPU limit avoids throttling the JVM when cores are idle.
53. **JVM memory in a container.** Heap is only part of it: ~250 MB lives outside the heap
   (metaspace, JIT code, thread stacks, network buffers). Size the heap as a percentage of the
   limit that leaves room for that (55%, not the default 75%), measured, not guessed.
54. **CrashLoopBackOff and OOMKilled.** Both are "the container keeps dying"; the reason is in
   `describe` (Last State: OOMKilled, exit 137) or `logs --previous` (the crashed attempt's log,
   e.g. `UnknownHostException`). A rolling update with readiness never removes the old pods, so a
   broken release stalls safely; `Recreate` has no such safety net.
55. **Gateway API vs Ingress.** Three objects for three roles: GatewayClass (which implementation),
   Gateway (listeners, owned by the platform), HTTPRoute (path → Service, owned by app teams).
   Rewrites and timeouts are typed fields, not controller-specific annotations. The controller
   (envoy-gateway pod) is the control plane; the Envoy pods it creates carry the traffic.
56. **Getting traffic into a cluster.** ClusterIP (inside only) → NodePort (a port on every node) →
   LoadBalancer (a cloud address in front of the NodePorts) → Gateway/Ingress (one L7 entry that
   routes by path or host). kind on a Mac has no real load balancer, so a fixed NodePort plus a
   published port stands in for it.
57. **Proxies and streaming.** A proxy in the path can break Server-Sent Events by buffering (nginx's
   default) or by a request timeout (Envoy's default 15 s). Set the timeout on the streaming route
   only; check by timing each event, not just the final status.
58. **"Running" is not "reachable".** A pod can be healthy while users can't reach it: the dead
   port-forward, the load balancer still pointing at node IPs from before a Docker restart. Follow
   the request hop by hop (browser → proxy → Service → pod) instead of trusting pod status.
59. **Immutable image tags = "what changed".** Tag each image with the commit SHA and never move it:
   the running image names the exact code, `git show <sha>` shows the change. `:latest` answers nothing.
60. **Multi-arch images.** A tag can hold several variants (amd64, arm64); each node pulls its own.
   Built for one CPU only → `ImagePullBackOff`, "no match for platform in manifest". JVM bytecode is
   portable, so only the runtime stage needs building per platform.
61. **Rolling update safety.** New pods that never become ready (bad image, crash) never take
   traffic, and old pods stay: a stuck rollout, not an outage. A pod that is ready but wrong (500s)
   is not caught by probes at all: only error rates catch it, and `rollout undo` fixes it (20 s).
62. **Exit codes on shutdown.** SIGTERM kills the JVM with 143 (128+15) even after a clean shutdown,
   so Kubernetes says `Error`. Handle SIGTERM, close the app, exit 0: then `Error` means a real crash.
63. **Change cause and rollout history.** `kubernetes.io/change-cause` is copied onto revisions by
   the controller: set it in the same patch as the image, or it rewrites the previous revision; a
   plain `rollout undo` keeps the bad deploy's cause unless you set a new one.
64. **Migrations during rolling updates (expand/contract).** Old and new pods share one schema for a
   while, and a rollback runs old code on the new schema. Only additive changes are safe in one step
   (Flyway skips "future" versions on rollback); renames and drops take several releases.
65. **A baseline before anomalies.** Metrics and logs only mean something next to normal: steady,
   realistic traffic (browsing, carts, orders, some declines and walk-aways) gives the "usual" error
   rate, latency and throughput that an incident departs from.
66. **Poisson arrivals.** Independent users arrive with random gaps (exponential, mean 60/rate s),
   not on a fixed beat: bursts and lulls happen naturally, as in production.
67. **ConfigMap as a live control.** A ConfigMap mounted as a directory is rewritten in place by the
   kubelet (within about a minute); an app that re-reads the file changes behaviour with no restart.
   Env vars and `subPath` mounts don't update.
68. **Structured logs.** One JSON object per line with fixed field names (ECS: `log.level`,
   `service.name`, `service.node.name`, `trace.id`): logs become queryable data, and two services in
   two languages answer the same query. Every line, or the pipeline needs a second parser.
69. **Trace context (W3C).** `traceparent` = version-traceid-spanid-flags. Each hop continues the
   trace id and starts its own span. Libraries pass it over HTTP and Kafka headers; across an
   asynchronous gap they can't see (the outbox), you store it and restore it yourself.
70. **MDC.** A per-thread map the logger adds to every line (trace id, order id). Pooled threads
   reuse it, so whatever you put in, you must remove.
71. **The endpoint-removal race.** Deleting a pod sends SIGTERM and removes it from the Service at
   the same time; kube-proxy and load balancers learn of the removal a moment later. Stop accepting
   too early and those requests are refused: a short preStop sleep closes the gap.
72. **The logs pipeline.** App → stdout → container runtime writes a file on the node → an agent per
   node (DaemonSet) tails it, adds labels, pushes to a store → queried by a UI or an API. Apps never
   write their own log files in containers: nobody collects them and a restart deletes them.
73. **Labels vs content (Loki).** Loki indexes only labels (namespace, pod, level): each distinct
   label set is a stream. Labels must be low-cardinality; ids (trace, order) go in the line or in
   structured metadata and are filtered at query time. Too many label values = index explosion.
74. **Kubernetes events are short-lived.** Scheduled, Killing, BackOff, OOMKilling, Unhealthy: the
   cluster's own record of what it did, deleted after 1 hour. Ship them to the log store or lose them.
75. **The observability system fails too.** Rate limits silently drop lines (only a metric says so);
   a restarting log store returns partial results. Missing logs don't prove nothing happened.
76. **Metrics vs logs.** Metrics are numbers over time (rate, errors, latency, memory, lag), cheap to
   store and query, and they show problems that write no log line (a stuck consumer, a slow leak, a
   full pool). Logs say what happened to one request. Metrics find when and where; logs say why.
77. **Pull scraping and service discovery.** Prometheus asks every target for its numbers every 15 s;
   targets are found through the Kubernetes API (annotated pods and Services), not listed by hand.
78. **RED and histograms.** Rate, Errors, Duration per endpoint. Latency as a histogram (buckets),
   so p95 is computed across all pods: per-pod percentiles can't be averaged.
79. **Measure from outside the thing that fails.** Consumer lag from the brokers, outbox backlog from
   every pod: a metric published only by the failing component disappears when it fails.
80. **kube-state-metrics.** Kubernetes objects as metrics: replicas wanted vs ready, restarts, limits,
   and the last termination reason (OOMKilled), kept in Prometheus after the pod is gone.
81. **A trace is a tree of spans.** One span per piece of work (a request, a SQL statement, an HTTP
   call, a Kafka send, an LLM call) with start, duration, status and attributes; each knows its
   parent. Laid out on a timeline, it shows where the time went. Logs say what; traces say where.
82. **Context propagation is what joins services.** The trace id travels in `traceparent` (HTTP and
   Kafka headers; for the outbox, a database column). Any hop that doesn't pass it on ends the trace
   there: an uninstrumented client, an SDK, a queue. Gaps in a trace are findings.
83. **Collector pattern.** Apps send telemetry to a collector, not to the store: the store can change,
   the collector adds infrastructure facts (pod, node), batches, buffers and samples in one place.
84. **Sampling.** Head sampling decides at the start (cheap, but may drop the one slow or failed
   request); tail sampling decides after the trace is complete (keeps errors and slow ones, but the
   collector must hold whole traces). At low volume: keep everything.
85. **Exemplars join metrics to traces.** A histogram bucket keeps the trace id of one request that
   fell in it, so a spike on a latency graph opens an example trace instead of a guess.
86. **Alert on symptoms users feel, with a `for:` window.** An alert rule is a condition that must
   hold for a while (blips don't page). Page on what users feel (checkout failing, latency); ticket
   on causes and early warnings (breaker open, lag). Thresholds come from a measured baseline.
87. **Graceful degradation hides failures from error-rate alerts.** When the code handles a
   dependency outage politely (order kept, 201 "pay later"), the 5xx rate stays 0 while revenue is
   0. Alert on the business outcome too (placed vs paid), not only on errors.
88. **Absence is invisible.** "Wanted 0, ready 0" looks healthy: scaling a single-replica worker to
   0 fires no replica alert. Its *effect* (outbox backlog) is what catches it: alert on what the
   component is for, not only on whether it runs.
89. **Runbooks and a service catalog are the on-call's memory.** One page per alert (means, check,
   fix) and one map of who depends on whom: the knowledge a senior brings, written down, for a
   person or an agent to follow.

