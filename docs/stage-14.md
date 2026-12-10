# Stage 14: Observability (K4–K10)

Phase 1's second half (D83, D84): give Kirana what an RCA agent needs: steady traffic, evidence
(logs, metrics, traces), alerts and runbooks, and an incident lab. Tests: `docs/phase-1-tests.md`.

## K4. Steady shopping traffic

**Built:** `infra/traffic/traffic.py` + `Dockerfile` (image `kirana-traffic:dev`, stdlib only);
`infra/k8s/external/traffic.yaml` (ConfigMap + Deployment); in `up.sh`; `infra/k8s/tests/k4.sh`
(6 checks). Decision D88. Run by Claude.

### What it does

```
traffic pod (external) ── Poisson arrivals, rate from /config/traffic.json ──┐
   50% browse      list a page, open 1–3 products                            │
   15% cart        browse + add 1–2 items, leave                             ├─► backend-web.kirana:8080
   35% buy         browse + cart + order → pay: 90% ok / 5% declined /       │
                   5% walk away (expiry job closes it)                       ├─► payment-mock.external:8090
    0% chat        one AI question (paid Gemini call; off by default)        └─► ai-api.kirana:8000
restocker (every 60 s, admin): stock < 20 → set to 200
summary line every 60 s: requests, errors, p95, orders, paid, declined, ...
```

### Run it

```bash
kubectl logs -n external deploy/traffic -f | grep summary         # one line per minute
kubectl edit cm traffic-config -n external                        # rate/mix; picked up in < 1 min
kubectl scale deploy/traffic -n external --replicas=0             # stop it
bash infra/k8s/tests/k4.sh                                        # 6 checks, ~3 min
```

### Results

| Test | Result |
|---|---|
| Steady load, 10 min at 60 sessions/min | 54–68 sessions and 9–36 orders every minute; **0 errors**; p95 43–95 ms; 217 orders PAID, all with a shipment id; 16 CREATED (declined / walked away, left to the expiry job) |
| Controls | rate 30 → 60 picked up in 7 s; 60 → 45 in 42 s (kubelet refresh of a mounted ConfigMap), no restart |

The baseline the later milestones compare against: **~0 server errors, p95 under 100 ms, ~20 orders
and ~18 payments a minute at 60 sessions/min.**

### Interview questions

1. Your load test sends a fixed 10 requests per second from one client and shows great latency.
   Production falls over at the same average rate. What did the test miss?
2. Why should an anomaly-detection or RCA system be built on top of a steady synthetic baseline,
   and what can synthetic traffic never show you?

## K5. Structured logs and one trace id across services

**Built:** backend: OpenTelemetry trace context (`spring-boot-micrometer-tracing-opentelemetry` +
`micrometer-tracing-bridge-otel`), Kafka observation, `TraceContextSupport` (outbox ↔ trace), V11
`outbox.traceparent`, `OrderLogContext` (order.id), ECS via `LOGGING_STRUCTURED_FORMAT_CONSOLE=ecs`,
`TracePropagationIntegrationTest`; image reads `JAVA_OPTS`; web `preStop` 5 s. kirana-ai:
`observability.py` (ECS formatter, OTel, Kafka header extraction), FastAPI + httpx instrumentation,
librdkafka logs through Python, `test_observability.py`. `infra/k8s/tests/k5.sh` (11 checks). D89.

### One trace, three pods, two services

```
08:35:19.993 kirana-backend backend-web     POST /products -> 201                       trace dab16db6…
08:35:20.496 kirana-backend backend-worker  Outbox relay: ProductUpserted -> catalog.v1 trace dab16db6…
08:35:22.436 kirana-ai      ai-catalog      POST …gemini-embedding-001 (embed)          trace dab16db6…
08:35:22.493 kirana-ai      ai-catalog      p2@46 152 -> ProductUpserted: indexed       trace dab16db6…
```

A payment: `verify` (web, http-nio thread) → relay (worker, scheduling thread) → fulfilment consumer
(worker, listener thread) → warehouse: one `trace.id`, `order.id` on every line.

### Run it

```bash
bash infra/k8s/tests/k5.sh
# one order's story (note --tail=-1: with -l, kubectl shows only 10 lines per pod by default)
kubectl logs -n kirana -l app=backend --tail=-1 --prefix | grep '"order.id":"906"'
kubectl logs -n kirana -l app=backend --tail=-1 --prefix | grep '<trace id>'
```

### Results

| Test | Result |
|---|---|
| JSON | every line since start, 5 Deployments (backend web/worker, ai-api/worker/catalog): ECS with log.level, service.name, service.node.name (pod); every request line has trace.id |
| Across Kafka | web (HTTP) → worker (relay) → worker (consumer): one trace id, order.id on all |
| Across services | curl's own `traceparent` → backend → relay → kirana-ai catalog consumer |
| Suites | backend CI green (with `TracePropagationIntegrationTest`); kirana-ai 183 passed |

### Found on the way

- **No trace propagation at all at first**: `management.tracing.export.enabled=false` (meant as "no
  exporter yet") also makes Boot skip the W3C propagator. Caught by the new integration test.
- **Lines that weren't JSON**: `Picked up JAVA_TOOL_OPTIONS` (JVM, stderr: switched to `JAVA_OPTS`
  with `exec`), librdkafka's `%3|…|FAIL|` lines (C library writing to stderr: routed into Python
  logging), uvicorn's startup lines (logging set up at import).
- **IPv6 noise**: `host.docker.internal` resolves to an IPv6 address pods can't reach; librdkafka
  tried it first on every connect. Clients now use IPv4.
- **Refused connections during a rollout** for callers that use the Service directly (the traffic
  pod), not via Envoy: the endpoint-removal race. preStop sleep 5 s: 0 of 101,482 failed after.
- The relay logged "for order 152" for a product event: now "for key" on catalog.v1.
- `kubectl logs -l` returns 10 lines per pod unless `--tail=-1`: a trace looked broken until then.

### Interview questions

1. A request writes to an outbox; a relay publishes it seconds later; a consumer in another service
   handles it. How do you make all three show up under one trace, and what breaks it?
2. Why do structured logs need the same field names across services, and who should own that schema?

## K6. Logs pipeline: Alloy → Loki → Grafana

**Built:** namespace `observability`; Helm: `loki` (grafana/loki 7.7.0, Loki 3.6), `alloy-logs` and
`alloy-events` (grafana/alloy 1.16.0), `grafana` (grafana-community/grafana 14.7.1, Grafana 13.3);
values in `infra/k8s/observability/`; route `/grafana`; Gateway admits routes from `observability`;
backend logs to stdout only; all in `up.sh`; `infra/k8s/tests/k6.sh` (8 checks). D90. Run by Claude.

### The picture

```
every node:  pod stdout → /var/log/pods/…/0.log → alloy-logs (DaemonSet) ─┐  labels: namespace, pod, container,
                                                                          │  app, component, node, level, service_name
API server:  Kubernetes events (kept 1 h) → alloy-events (1 pod) ─────────┤  metadata: trace_id, order_id
                                                                          ▼
                                                       loki-0 (single binary, 5 Gi volume, 7 days)
                                                                          ▲
browser → localhost/grafana → Envoy → grafana ──── Loki data source ──────┘   (the RCA agent: same API)
```

### Use it

Grafana: **http://localhost/grafana** (admin / kirana-grafana) → Explore → Loki.

```logql
{namespace="kirana"}                                         # everything from the shop
{namespace="kirana", level="ERROR"}                          # errors only (level is a label: cheap)
{namespace="kirana"} | trace_id="4e5526771a78f318eb613492143e2875"   # one request's whole story
{namespace="kirana"} | order_id="3015"                       # one order, every pod
{job="kubernetes-events"} |= "OOMKilling"                    # what the cluster did
{namespace="kirana", app="backend"} | json | message =~ ".*Dead-lettered.*"
```

### Results

| Test | Result |
|---|---|
| Ingestion | a marker written to all 8 kirana pods' stdout: all in Loki after **2 s** |
| By trace | `|= "<trace id>"` and `| trace_id="…"`: web request + worker relay + worker consumer |
| Pod restart | deleted pods (frontend, ai-worker, ai-catalog): earlier lines searchable by the old pod name |
| Kubernetes events | in Loki seconds later. **After 65 min**: `kubectl get events` for the deleted ai-worker pod → 0 (API server dropped them); Loki → `Killing`, `SuccessfulDelete` still there |
| Loki drops | `loki_discarded_samples_total` 0 after raising the ingestion limit |

### Found on the way

- **36,998 lines dropped** when Alloy first started: it pushed every existing log file at once, over
  Loki's 4 MB/s default (`loki_discarded_samples_total{reason="rate_limited"}`). Raised to 16 MB/s;
  steady traffic is far below. ai-catalog's and ai-worker's older lines were the ones lost.
- **Partial results without an error** right after restarting Loki (WAL replay): a series query missed
  pods that were there a minute later.
- Alloy config: `loki.process` needs `forward_to`; the DaemonSet skipped the control-plane node
  (taint) until it tolerated everything.
- The Grafana chart moved to `grafana-community`; `grafana/grafana` is deprecated. That repo also
  has a Grafana MCP server chart (for the RCA agent later).
- `/health` probe lines have no trace id on purpose (excluded from tracing).
- **OOMKilled is not an event.** OOM drill (web limit 350 Mi): `describe` shows `Reason: OOMKilled,
  Exit Code: 137`, but events only say `BackOff` / `Unhealthy`, and the app's log just stops (the
  kernel kills it; nothing is logged). Once the pod is gone, the reason is gone: K7's
  kube-state-metrics (`kube_pod_container_status_last_terminated_reason`) keeps it.

### Interview questions

1. Your log store bill and query latency doubled after someone added `user_id` as a label. Why,
   and what should they have done instead?
2. A pod was OOMKilled at 3 a.m.; you look at 9 a.m. `kubectl get events` shows nothing and the pod's
   logs are from the new container. Where is the evidence, and how do you make sure it exists next time?

## K7. Metrics: Prometheus, kube-state-metrics, kafka-exporter, one dashboard

**Built:** backend `/actuator/prometheus` (histograms, breakers, outbox, cache; `MetricsConfig`,
`MetricsIntegrationTest`), actuator on 8081 in the cluster; Helm `prometheus` (31.0.2, Prometheus 3.16,
+ kube-state-metrics) and `kafka-exporter` (4.2.0); Grafana Prometheus data source + dashboard sidecar;
`dashboards/build_overview.py` → `kirana-overview.json` (24 panels); `infra/k8s/promq` (PromQL from the
terminal); `deploy.sh` applies the rendered manifest; `tests/k7.sh` (13 checks). D91. Run by Claude.

### Use it

Grafana → Dashboards → **Kirana overview** (http://localhost/grafana). Rows: RED (requests/s, 5xx %,
p95, paid orders/min, per endpoint, Envoy per route) · outbox and Kafka (backlog, oldest age, lag per
group, dead letters) · dependencies (breakers, DB pool, cache hit ratio) · pods (memory vs limit, heap,
CPU, restarts and last exit reason, ready vs wanted).

```bash
infra/k8s/promq 'sum by (uri) (rate(http_server_requests_seconds_count{application="kirana-backend"}[2m]))'
infra/k8s/promq 'sum by (consumergroup) (kafka_consumergroup_lag)'
bash infra/k8s/tests/k7.sh
```

### Results

| Test | Result |
|---|---|
| Scraping | 15+ targets, all up: backend ×3 (8081), kube-state-metrics, kafka-exporter, cAdvisor ×3, kubelets, API server, CoreDNS, Envoy (Gateway proxy and controller) |
| RED | per endpoint: `/products` p95 230 ms, `/orders` 400 ms, verify 300 ms; no 5xx; cache hit ratio 82% |
| Outbox gauge | worker stopped: waiting 12 → 24 → 49, oldest 30 → 65 → 110 s; worker back: 0 within 30 s |
| Kafka lag | warehouse-mock at 0: `kirana-fulfilment` lag 0 → 14 → 32 → 43 → 69 in 3 min, `kirana-refunds` (same topic) stayed 0; warehouse back: 0 within 45 s |
| Breaker | payment-mock `down`: worker's breaker OPEN first (+30 s, its reconciler), then both web pods (+60 s); back to normal: one pod HALF_OPEN, then all CLOSED (+80 s) |
| Memory trend | heap allowed 90% in a separate pod: at 640 Mi it climbed 379 → 503 MiB and leveled off (no kill: the GC kept up); at 470 Mi: 415 idle → 464 MiB under load, **OOMKilled ×4**, and `kube_pod_container_status_last_terminated_reason{reason="OOMKilled"}` kept in Prometheus |

### Found on the way

- **Actuator was public**: `http://localhost/api/actuator/health` → 200 since K2. Now on 8081, not
  in the Service: 404.
- **A metric published by the failing thing vanishes with it**: the outbox gauge first ran only on
  the worker, the drill being "stop the worker". Now every backend pod reports it.
- The lab's `OutboxStats` counts every published row (a scan per call): the gauges use their own
  query on the partial index.
- Breakers are per pod: during the outage pods disagreed for 30 s; the dashboard counts pods per state.
- Envoy is scraped for free (Envoy Gateway annotates its pods): responses per route and class,
  including requests that never reached a pod.
- A JVM that is allowed a big heap doesn't necessarily use it: with garbage that dies young, memory
  plateaus. An OOM needs either a leak or a limit below the plateau.
- `kube_pod_container_status_last_terminated_reason` has no series until a container has ended once.
- Drill slip of mine: the load script captured the old pod's IP during a rollout (620 failures
  against a pod that was gone).

### Interview questions

1. Your consumer is stuck, and the lag metric the consumer itself publishes shows nothing. Why, and
   where should lag come from?
2. Two pods report p95 = 200 ms and 900 ms. Why can't you average them, and what do you store instead?

## K8. Tracing: OpenTelemetry → Alloy → Tempo, with log, metric and trace links

**Built:** Helm `tempo` (grafana-community 3.2.1, Tempo 3.1: one pod, 5 Gi, 7 days) and
`alloy-traces` (the collector: OTLP in, Kubernetes attributes added, batched, OTLP out to Tempo).
Spans come from Envoy (EnvoyProxy `telemetry.tracing`, so the trace starts at the front door), the
backend (OTLP exporter; SQL spans from `datasource-micrometer`; payment and warehouse calls from
`TracedHttpClients`, named by host; `TracingConfig` drops idle work) and kirana-ai (OTLP exporter; one span per LLM
call and per embedding call). Grafana: Tempo data source, Loki `trace_id` → trace, trace → logs,
Prometheus exemplars (dots on the p95 panel → trace). `tests/k8.sh` (11 checks). D92. Run by Claude.

### The picture

    Envoy ──┐
    backend-web, backend-worker ──┼── OTLP ──▶ alloy-traces ──▶ Tempo ◀── Grafana (search, timeline)
    ai-api, ai-worker, ai-catalog ┘           (+ pod, deployment, node)        ▲
                                                                     Loki trace_id │ Prometheus exemplars

Apps know only the collector's address. The trace id is the one from K5: the same id is in every log
line (Loki), in the exemplars next to latency buckets (Prometheus), and is the key of the trace (Tempo).

### Use it

Grafana → Explore → **Tempo** → Search (service, span name, duration > 1s, status = error), or TraceQL:

```
{ resource.service.name = "kirana-backend" && kind = server && duration > 1s }   # slow requests
{ kind = client && duration > 1s }                                               # slow dependencies
{ resource.k8s.deployment.name = "backend-web" } && { name = "orders.v1 process" } # one order, web → worker
```

From a log line in Loki: the **Open trace** link on its `trace_id`. From a trace: **Logs for this
span**. From the dashboard's "p95 latency by endpoint": click a dot.

```bash
bash infra/k8s/tests/k8.sh
```

### Results

| Test | Result |
|---|---|
| Front door | `GET /api/products`: Envoy `ingress` → `router … egress` → `http get /products` → Redis `get`/`set` → `connection` (148 ms: Hikari borrow) → 4 × `query`; each span carries its pod |
| One order, one trace | `http post /orders/{id}/payment/verify` (backend-web: update, outbox insert) → 90 ms later `outbox publish orders.v1` (backend-worker) → `orders.v1 send` → 2 × `orders.v1 process` (fulfilment, refunds) → `HTTP POST` to the warehouse 11 ms → shipment update |
| Into Python | `PUT /products/102` → outbox → `catalog.v1 send` → `consume catalog.v1` (ai-catalog) → `embed gemini-embedding-001` 712 ms → Qdrant upsert: 5 services, one trace |
| A slow chat | 93.7 s at Envoy: `llm gemini` 15.8 s, Qdrant 76 ms, backend `/products/batch` 62 ms (3 queries), **`llm gemini` 75.7 s**. Before the LLM span existed, the same trace showed 56 s inside ai-api with nothing under it (Gemini answered 503 "high demand", only the log said so) |
| Drill: payment-mock slow (+1.5 s) | metrics: only `/orders` p95 moved (0.4 → 1.76 s); TraceQL `duration > 1s`: every hit is `http post /orders`; the trace: 1,581 ms, of which **one `HTTP POST` = 1,518 ms**, 20+ SQL statements together ~30 ms. Restored |
| Planned test: Toxiproxy on Redis | backend-web's Redis sent through Toxiproxy (`REDIS_PORT=26379` for the drill). **+500 ms**: no Redis span at all; the trace has 260 ms with nothing in it, the logs say "Redis command timed out" then "Redis circuit open, skipping Redis", the breaker metric shows OPEN. **+150 ms** (under the 200 ms command timeout): the Redis `get` span is 156 ms of a 187 ms request. Restored |
| Idle work | relay polls (2/s) and gauge SQL make no traces: `{ name =~ "task outboxRelay.*" }` → 0 |
| Links | Loki line's `trace_id` → its Tempo trace; 135 latency series with exemplars |

### Found on the way

- **The trace stopped at our side of every outgoing call**: payment and warehouse clients are plain
  `java.net.http.HttpClient`, which neither makes spans nor sends `traceparent` (K5 assumed only the
  warehouse). Wrapped with Micrometer's `MicrometerHttpClient` (`TracedHttpClients`).
- **The wrapped calls were all named `HTTP POST`** with only the path: in the drill, you couldn't
  tell the payment gateway from the warehouse. Now `HTTP POST payment-mock` + `server.address`.
- **The Gemini SDK makes no spans** through the httpx instrumentation: 56 s of a chat had no child.
  The adapter's base class now records one span per call (`gen_ai.*` attributes, tokens, error).
- **Every 500 ms the relay would have made a trace** (~170,000 empty traces a day), and the outbox
  gauges' SQL one more per scrape: `TracingConfig` traces neither.
- Spring Boot 4: an empty OTLP endpoint still creates the exporter, which fails startup; the address
  is set only in the cluster (`MANAGEMENT_OPENTELEMETRY_TRACING_EXPORT_OTLP_ENDPOINT`).
- `datasource-micrometer` 2.3 needs Boot 4.1; 2.2.1 is the 4.0 line.
- A cached `GET /products` has no SQL spans: the trace shows the cache working (k8.sh asks for a
  random far page to reach the database).
- The traffic generator calls `backend-web` directly, not through the Gateway, so its traces start in
  the backend and Envoy's numbers don't include the baseline. Pointing it at the Gateway is an option.
- ai-catalog checks and re-creates the Qdrant collection's indexes on every event (6 extra calls,
  ~300 ms). Seen only in the trace. Not fixed.
- **A Redis command that times out leaves no span**: the request just has an unexplained gap. The
  explanation is in the log line and the breaker metric, not the trace. The planned "+500 ms on
  Redis" can't show a slow Redis span either: the 200 ms command timeout and the breaker (Stage 5)
  cut it off and serve from Postgres. Good K10 material: the agent must read all three signals.
- Toxiproxy wasn't running (the cluster bypasses it); `docker compose up toxiproxy` also starts
  compose's payment-mock, which clashes with the cluster's on 8090: use `--no-deps`.
- Tempo's chart can't drop the Jaeger receiver (its templates need it): left on, unused.

### Interview questions

1. Your service's p95 doubled. Walk through how you'd go from the dashboard to the line of code,
   using metrics, traces and logs, and what each one can't tell you.
2. Why put a collector between the apps and the trace store instead of exporting directly, and where
   would you do sampling at 10,000 requests a second (head vs tail), and what does each lose?

## K9. Operability, lite: alert rules, runbooks, service catalog

**Built (D93, Ravi: lite):** 12 Prometheus alert rules (`observability/alert-rules.yaml`, a second
values file; no Alertmanager, no webhook: a person starts the RCA agent, which reads what is firing);
one runbook per alert in `docs/runbooks/` (+ README with "start here"); `docs/service-catalog.yaml`
(every Deployment, the compose infrastructure and Gemini: dependencies with "what happens when it is
down", owner, Loki/Prometheus/Tempo selectors, alerts); `kirana-rca/docs/PROBLEM.md` updated (a
person triggers; alert state is evidence); `tests/k9.sh` (7 checks). Run by Claude.

### Use it

```bash
infra/k8s/promq 'ALERTS{alertstate="firing"}'      # what is firing (Grafana → Alerting shows the same rules)
bash infra/k8s/tests/k9.sh
```

Each alert: `severity` (page / ticket), `service` (catalog name), `runbook` (path). Pages:
CheckoutFailing, BackendErrorRateHigh, BackendLatencyHigh, OutboxBacklogStuck, DbPoolSaturated,
PodCrashLooping, DeploymentReplicasMissing. Tickets: KafkaConsumerLagHigh, DeadLettersAppearing,
CircuitBreakerOpen, ContainerOOMKilled, ScrapeTargetDown.

### Results

| Drill | Alerts (time after the fault) | After the fix |
|---|---|---|
| backend-worker → 0 and payment-mock `down` | CircuitBreakerOpen firing +2.5 min; OutboxBacklogStuck firing +3.5 min. **CheckoutFailing (5xx only): never** | both resolved within 60 s |
| warehouse-mock → 0 | KafkaConsumerLagHigh pending +2.5 min (lag > 50), firing +7.5 min | resolved within 60 s |
| payment-mock `down` (CheckoutFailing with "placed but not paid") | 10 min window, 25%: still pending at +7.7 min. 5 min window, 50%, `for: 2m`: CircuitBreakerOpen +2.5 min, **CheckoutFailing firing +4.5 min** | resolved +3 min (the window) |
| backend-web `DB_PORT=5999` (new pod crash-loops) | PodCrashLooping firing +1 min (6 restarts in 7.5 min); ScrapeTargetDown +3.5 min (the crashing pod's metrics page); DeploymentReplicasMissing **not** firing: the 2 old pods kept serving (correct: users unaffected) | PodCrashLooping resolves when the 15 min window passes |
| Normal traffic | 0 firing (k9.sh: 7/7 before the drills) | |

Not drilled here (their faults are K10 incidents): BackendErrorRateHigh (bad deploy),
DeadLettersAppearing (poison message), ContainerOOMKilled (K7 drill showed the metric), DbPoolSaturated,
DeploymentReplicasMissing. BackendLatencyHigh went pending (not firing) during drill D's cleanup.

### Found on the way

- **A handled outage has no errors.** With payments down, `POST /orders` answers 201 "payment
  temporarily unavailable" (Stage 5's graceful saga): 5xx rate 0, paid orders 0. CheckoutFailing
  now also fires on "orders placed, under 50% paid". Alert on the business outcome, not only errors.
- **The first fix was too slow**: a 10-minute ratio window plus `for: 3m` needed ~10 min to page.
  Window length is detection delay; 5 min + 2 min fires in 4.5 min.
- **"Worker at 0" fires no replica alert**: wanted 0, ready 0 looks healthy. OutboxBacklogStuck
  catches it (the worker's job), in 3.5 min. The payment and refund jobs stop too, silently.
- One crash-looping pod fires two alerts (PodCrashLooping + ScrapeTargetDown); one payment outage
  fires two (CircuitBreakerOpen + CheckoutFailing). The catalog ties each pair to one cause.
- `k9.sh`'s "no false alarms in 30 min" fails for 30 min after any drill, by design.

### Interview questions

1. Your payment provider is down, but your error-rate alert is silent. How is that possible, and
   what would you alert on instead?
2. How do you pick an alert's window and `for:` duration? What do you trade when you shorten them?

## K10. Incident lab

**Built (D94):** `infra/k8s/incidents/`: 15 incidents (inject.sh, restore.sh, ground-truth.yaml
each), `lab.sh` (list / inject / verify / restore / status), `lib.sh` (evidence checks: alerts,
PromQL, Loki, Tempo, Kubernetes events, change-causes), `validate.sh` (proves the answer keys), a
README with the eval-hygiene rules. Supporting: postgres-exporter (+ V12 pg_stat_statements),
compose Postgres at 2 CPUs, branches `incident/bad-deploy` and `incident/ai-broken-package`, the
planted latent bug (PackSize.unitPrice). Run by Claude.

### Validation (answer key evidence visible, minutes after injection)

| Incident | Result |
|---|---|
| worker-at-zero | 5/5 in 4 min |
| db-high-cpu | 5/5 in 1 min (postgres-exporter's top statement = the report query) |
| latent-bug | 5/5 in 8 min |
| qdrant-down | 3/3 in 1 min |
| gemini-bad-key | 5/5 in 1 min |
| ai-broken-package | 5/5 in 2 min |
| warehouse-down | 4/6: lag alert too slow at threshold 50 (fixed: 20), retry log rarer than the 10 min look-back (fixed: 30 min) |
| redis-slow | 4/5: a flapping breaker never satisfied `for: 2m` (fixed: max_over_time in CircuitBreakerOpen) |
| payment-outage | 6/7: 503 from the gateway wasn't an error span (check now uses the status; backend fix below) |
| jwt-secret-missing, oom-crash, bad-config-crashloop, bad-deploy, db-down, poison-message | written, not yet validated (stopped by Ravi to move to the agent) |

### Found on the way

- **Handled failures are invisible to `status = error`.** A 500 produced by our exception handler
  and a dependency's 503 were both recorded as successful spans (`exception="none"` in metrics).
  Fixed in the backend: handlers attach the exception to the request's observation, a filter marks
  client spans with 5xx as errors (Micrometer marks a span ERROR only via `observation.error()` or a
  key named `error`). Committed; deployed with the next backend deploy.
- A flapping circuit breaker evades a `for:` window; alert on `max_over_time`.
- Thresholds set from a quiet baseline can be slow to reach under real rates (lag 50 = 13 min).
- Log checks must look back over the whole incident: retry warnings back off.
