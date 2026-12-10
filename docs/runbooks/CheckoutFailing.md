# CheckoutFailing

**Means:** for 3 min, either
- **errors:** over 5% of `POST /orders` and `POST /orders/{id}/payment/verify` answered 5xx, or
- **nobody pays:** orders are being placed (201) but under 50% of them get paid (normal: ~88%), measured over 5 min.
  This is how a payment outage looks: checkout degrades gracefully (Stage 5), keeps the order and
  answers 201 "payment temporarily unavailable", so there are **no errors at all**. Found in the
  K9 drill: an error-rate alert alone stayed silent while paid orders were 0.

**Users feel:** they can't place an order, or they can but can't pay. Revenue stops. **Page.**

## Check

1. Which kind? Errors by endpoint and status, and the paid / placed ratio:
   ```bash
   infra/k8s/promq 'sum by (uri, status) (rate(http_server_requests_seconds_count{application="kirana-backend", uri=~"/orders.*"}[5m]))'
   ```
   201 on `/orders` but ~0 on `verify` = nobody can pay: almost always the payment gateway. Loki:
   `{namespace="kirana", component="web"} |= "is unavailable"` → `Order 123 placed, but Kirana test
   gateway is unavailable: ...`. 500 = a bug or an unhandled failure.
2. Is a dependency down? Breakers first (payment-mock, redis):
   ```bash
   infra/k8s/promq 'max by (name) (resilience4j_circuitbreaker_state{state="open"})'
   curl -s localhost:8090/admin/mode            # payment-mock fault mode (normal|slow|down|flaky|hang)
   ```
3. What did the failing requests say? Loki:
   `{namespace="kirana", component="web", level=~"WARN|ERROR"} |= "rder"`
   `Payment unavailable: ...` = the gateway; a stack trace = our code.
4. Open one failing request's trace: Tempo `{ name = "http post /orders" && status = error }`.
   Which child span is red or long?
5. Did something change? `kubectl rollout history deploy/backend-web -n kirana | tail -3`.
   A deploy minutes before the alert is the first suspect.

## Causes → fix

| Cause | How you know | Fix |
|---|---|---|
| Payment gateway down or slow | orders 201 but none paid; `placed, but ... is unavailable` / `Payment unavailable` (503 on Pay now); breaker `payment-mock` OPEN; `HTTP POST payment-mock...` spans failing | The gateway's problem; orders are kept. Wait; check the gateway. In the lab: `curl -X POST localhost:8090/admin/mode -H 'Content-Type: application/json' -d '{"mode":"normal"}'` |
| Bad deploy | 500s with a stack trace; started right after a rollout | `infra/k8s/deploy.sh undo` |
| Database | 500s mentioning connections; DbPoolSaturated firing | [DbPoolSaturated](DbPoolSaturated.md) |
| backend-web pods missing | DeploymentReplicasMissing / PodCrashLooping firing; Envoy 503s | [PodCrashLooping](PodCrashLooping.md) |

## Related

Catalog: `backend-web` → `payment-mock`, `postgres`. Often fires with CircuitBreakerOpen
(payment-mock) or BackendErrorRateHigh.
