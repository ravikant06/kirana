# BackendLatencyHigh

**Means:** an endpoint's p95 latency was over 1 s for 5 min (normal: under 100 ms). Computed from
the histogram of all backend pods together.
**Users feel:** slow pages; at the extreme, timeouts. **Page.**

## Check

1. Which endpoint, and how slow:
   ```bash
   infra/k8s/promq 'histogram_quantile(0.95, sum by (le, uri) (rate(http_server_requests_seconds_bucket{application="kirana-backend"}[5m])))'
   ```
2. **Where the time goes: traces.** On the dashboard's "p95 latency by endpoint", click a dot
   (an exemplar) to open a slow request. Or Tempo:
   `{ resource.service.name = "kirana-backend" && kind = server && duration > 1s }`, then
   `{ kind = client && duration > 500ms }` for the slow dependency call.
   - one long `HTTP POST <host>` span → that host (payment-mock, warehouse-mock) is slow
   - long `connection` spans → waiting for a DB connection ([DbPoolSaturated](DbPoolSaturated.md))
   - long `query` spans → a slow SQL statement (the span has the SQL text)
   - long `get` / `set` / `evalsha` → Redis is slow
   - **a gap with no span** → often a Redis command that timed out (timed-out commands leave no
     span); check Loki for `Redis command timed out`
3. CPU and memory of the pods (dashboard row "Pods"): throttled CPU or GC pressure slows everything.

## Causes → fix

| Cause | How you know | Fix |
|---|---|---|
| Payment gateway slow | `HTTP POST payment-mock...` span = most of the request; only `/orders` slow | the gateway's problem; the 5 s read timeout and breaker cap the damage. Lab: payment-mock mode `normal` |
| Redis slow | Redis spans long, or gaps + `Redis command timed out`; breaker `redis` may OPEN (then requests go to Postgres) | check Redis (`docker logs kirana-redis-1`); the fallbacks keep the shop up |
| DB pool exhausted | long `connection` spans; `hikaricp_connections_pending > 0` | [DbPoolSaturated](DbPoolSaturated.md) |
| Bad deploy (slow code, N+1 queries) | started at a rollout; many `query` spans per request | `infra/k8s/deploy.sh undo` |

## Related

Catalog: `backend-web`. Often with CircuitBreakerOpen. The K8 drills (docs/stage-14.md) show both
the slow-payment and slow-Redis traces.
