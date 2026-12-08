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
