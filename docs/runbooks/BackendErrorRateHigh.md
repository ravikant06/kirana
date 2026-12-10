# BackendErrorRateHigh

**Means:** one endpoint (`uri` label) answered 5xx to over 5% of its requests for 5 min.
**Users feel:** that page or action fails. **Page.**

## Check

1. Which endpoints and statuses, and since when (Grafana → Kirana overview → "Errors / s by
   endpoint and status"):
   ```bash
   infra/k8s/promq 'sum by (uri, status) (rate(http_server_requests_seconds_count{application="kirana-backend", status=~"5.."}[5m]))'
   ```
   One endpoint = a feature or the dependency it uses. All endpoints = the database, a bad deploy,
   or the pods.
2. The errors themselves: Loki `{namespace="kirana", component="web", level="ERROR"}`. Group by
   message: one repeated exception is the answer more often than not.
3. One failing request end to end: Tempo `{ resource.service.name = "kirana-backend" && status = error }`.
4. What changed: `kubectl rollout history deploy/backend-web -n kirana | tail -3`, and the commit:
   `git show --stat <sha>`.
5. Dependencies: `infra/k8s/promq 'ALERTS{alertstate="firing"}'`: DbPoolSaturated, CircuitBreakerOpen?

## Causes → fix

| Cause | How you know | Fix |
|---|---|---|
| Bad deploy | errors start at a rollout; a new exception in the logs | `infra/k8s/deploy.sh undo` |
| Dependency down without a fallback | the error names Postgres / MinIO / the gateway; breaker OPEN | fix or wait for the dependency; see its catalog entry |
| Database schema mismatch | `column ... does not exist` (a migration and old pods) | finish the rollout, or undo; migrations must be additive (K3) |

Only the `uri` with the alert is affected; Envoy's view (incl. requests that never reached a pod):
"Front door (Envoy) responses by class".

## Related

[CheckoutFailing](CheckoutFailing.md) (the same, for checkout only), [BackendLatencyHigh](BackendLatencyHigh.md).
