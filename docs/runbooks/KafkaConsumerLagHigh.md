# KafkaConsumerLagHigh

**Means:** a consumer group is over 20 records behind on a topic for 5 min (normal: 0–1). Read
from the brokers by kafka-exporter, so it keeps reporting when the consumer itself is down.
**Users feel:** depends on the group (below): late shipping, late refunds, a stale assistant.
**Ticket.**

| Group | Topic | Runs in | When behind |
|---|---|---|---|
| kirana-fulfilment | orders.v1 | backend-worker | paid orders not sent to the warehouse |
| kirana-refunds | orders.v1 | backend-worker | late-payment refunds wait |
| kirana-payments | payments.v1 | backend-worker | webhook events (paid, refunded) applied late |
| kirana-ai-catalog | catalog.v1 | ai-catalog | the assistant searches an old catalog |
| kirana-ai-ingest | kb.documents.v1 | ai-worker | new knowledge-base documents not searchable |

## Check

1. Which group, and is it moving at all (lag growing = stuck; lag high but falling = catching up)?
   ```bash
   infra/k8s/promq 'sum by (consumergroup, topic) (kafka_consumergroup_lag)'
   ```
   Only one group on a topic behind (e.g. fulfilment, while refunds on the same topic is at 0)
   → that group's own dependency, not Kafka.
2. Is the consumer pod running (table above)? `kubectl get pods -n kirana`.
3. What is it doing? Its logs:
   - fulfilment: `{namespace="kirana", component="worker"} |= "warehouse unavailable"`
     = the warehouse is down; the listener retries and the partition waits (by design: order).
   - ai-catalog / ai-worker: `{namespace="kirana", app="kirana-ai", component="catalog"}`;
     Gemini errors (`503`, `quota`) stop indexing.
4. Members of the group: `docker exec kirana-kafka-1 /opt/kafka/bin/kafka-consumer-groups.sh
   --bootstrap-server localhost:9092 --describe --group <group>` (no members = consumer down).

## Causes → fix

| Cause | How you know | Fix |
|---|---|---|
| Downstream down (warehouse-mock, payment gateway, Gemini) | the consumer logs retries; `HTTP POST warehouse-mock...` spans failing | fix the dependency; lag drains by itself (measured: 69 → 0 in 45 s) |
| Consumer pod down / at 0 | no pod, no group members | scale it back / see [PodCrashLooping](PodCrashLooping.md) |
| A record that always fails | one partition stuck, the same offset retried, then dead-lettered | [DeadLettersAppearing](DeadLettersAppearing.md) |

## Related

Catalog: `kafka`, `backend-worker`, `ai-catalog`, `ai-worker`.
