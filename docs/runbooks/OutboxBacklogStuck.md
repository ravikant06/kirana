# OutboxBacklogStuck

**Means:** the oldest event in the `outbox` table has waited over 60 s to be sent to Kafka, for 2
min (normal: under 1 s; the relay sends every 0.5 s). Reported by every backend pod, so it keeps
working when the worker is gone.
**Users feel:** nothing at first: orders are placed and paid. Then shipping, refunds and the AI
catalog fall behind, because the events that start them don't arrive. Nothing is lost: the events
wait in Postgres. **Page** (the longer it waits, the bigger the catch-up).

## Check

1. Is the worker running? It is the only pod that runs the relay.
   ```bash
   kubectl get deploy backend-worker -n kirana        # READY 1/1?
   kubectl get pods -n kirana -l component=worker
   ```
   0 replicas → someone scaled it down (`kubectl rollout history`, events in Loki
   `{job="kubernetes-events"} |= "backend-worker"`). CrashLoop → [PodCrashLooping](PodCrashLooping.md).
2. Is the relay failing? Loki `{namespace="kirana", component="worker"} |= "Outbox relay"`:
   `not published yet (<error>); N later rows wait` = Kafka refuses or is unreachable.
3. Is Kafka up? `docker ps | grep kirana-kafka-1`; Kafka UI http://localhost:8085.
4. How big: `infra/k8s/promq 'max(kirana_outbox_waiting)'`.

## Causes → fix

| Cause | How you know | Fix |
|---|---|---|
| backend-worker at 0 replicas | READY 0/0; a ScalingReplicaSet event | `kubectl scale deploy/backend-worker -n kirana --replicas=1` |
| backend-worker crashing | restarts, CrashLoopBackOff | see [PodCrashLooping](PodCrashLooping.md) |
| Kafka down / unreachable | relay warns `not published yet`; Kafka container stopped | `docker compose -f infra/docker-compose.yml up -d kafka` |

After the fix the backlog drains in seconds (measured: 49 events, 30 s). Order is kept per order.

## Related

Catalog: `backend-worker` → `kafka`. Then expect KafkaConsumerLagHigh to rise briefly while the
consumers catch up.
