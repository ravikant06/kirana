# CircuitBreakerOpen

**Means:** on at least one backend pod, a circuit breaker has been OPEN at some point in every
5-minute window for 2 min (steadily open, or flapping open / closed): too many recent
calls to that dependency failed or were too slow, so calls now fail fast without trying. Every 30 s
or so it lets a few through (HALF_OPEN) to test; enough successes close it again. Each pod has its
own breakers: pods can disagree for a while.
**Users feel:** depends on the breaker:

| Breaker | Dependency | While OPEN |
|---|---|---|
| payment-mock | payment gateway | checkout answers 503 "Payment unavailable" (orders kept); reconciler waits |
| payment-razorpay, payment-stub | other gateways | only orders using them |
| redis | Redis | fallbacks: rate limiter allows all, cache bypassed (Postgres serves), flash-sale gate in Postgres. Slower, not down |
| minio | MinIO | image upload and image URLs fail |

**Ticket** (the fallback is working); CheckoutFailing pages if users are hurt.

## Check

1. Which breaker, on which pods:
   ```bash
   infra/k8s/promq 'max by (name, pod) (resilience4j_circuitbreaker_state{state="open"}) == 1'
   ```
2. Is the dependency actually down? Lab: `curl -s localhost:8090/admin/mode` (payment-mock);
   `docker ps` (redis, minio). Logs: `{namespace="kirana"} |= "circuit open"` and the errors just
   before it (`Redis command timed out`, `Payment unavailable: ...`).
3. Traces show the calls that tripped it: Tempo `{ kind = client && status = error }`, or long
   `HTTP POST payment-mock...` spans (slow counts as failure).

## Causes → fix

| Cause | How you know | Fix |
|---|---|---|
| Dependency down | its calls error; the mock's mode is `down` / container stopped | fix the dependency; breakers close by themselves within a minute |
| Dependency slow | calls time out (payment 5 s, Redis 200 ms) | as above; Redis over 200 ms is "down" to us |
| Stuck OPEN after recovery | dependency fine, breaker still OPEN on one pod | `curl -X POST localhost/api/system/breakers/<name>/reset -H "Authorization: Bearer <admin token>"` (that pod only) or wait |

## Related

Catalog: `backend-web` / `backend-worker` → the dependency. With payment-mock: CheckoutFailing.
