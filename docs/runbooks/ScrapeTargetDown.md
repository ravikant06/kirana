# ScrapeTargetDown

**Means:** Prometheus couldn't read a target's metrics page for 3 min (`up == 0`). Either the
target is down, or its metrics page is. Its metrics now have gaps, and alerts that use them can't
fire: a blind spot.
**Users feel:** nothing directly, unless the target is down for real. **Ticket.**

## Check

1. Which target (job, instance), and the error Prometheus got:
   ```bash
   infra/k8s/promq 'up == 0'
   kubectl get --raw "/api/v1/namespaces/observability/services/prometheus-server:80/proxy/api/v1/targets?state=active" \
     | python3 -c 'import json,sys; [print(t["scrapeUrl"], t["lastError"]) for t in json.load(sys.stdin)["data"]["activeTargets"] if t["health"]!="up"]'
   ```
2. Is the pod running? A pod that is gone usually disappears from the target list instead; a pod
   that runs but times out (`context deadline exceeded`) is overloaded or stuck.
3. Backend: actuator is on port 8081 in the cluster (`MANAGEMENT_SERVER_PORT`). If a deploy changed
   that or the `prometheus.io/port` annotation, the scrape breaks while the app is fine.

## Causes → fix

| Cause | How you know | Fix |
|---|---|---|
| Pod down / restarting | pod not Ready | see [PodCrashLooping](PodCrashLooping.md) |
| Pod overloaded | `context deadline exceeded`, high CPU | the pod's problem first |
| Wrong port / path after a change | `connection refused` / 404, app healthy | fix the annotation or management port; `deploy.sh undo` |
| kafka-exporter can't reach Kafka | job kafka-exporter down, Kafka stopped | start Kafka; lag metrics come back |

## Related

Catalog: `prometheus`. While a target is down, its alerts (lag, outbox, breakers) are silent: check
the service by hand.
