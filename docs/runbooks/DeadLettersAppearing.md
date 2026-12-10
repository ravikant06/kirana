# DeadLettersAppearing

**Means:** at least one record landed on a `<topic>-dlt` topic in the last 15 min. A consumer
tried it 4 times (1 s apart) and gave up, or it could never succeed (not valid JSON, unknown event
type). Normal: none.
**Users feel:** one order's side effect didn't happen (not shipped, not refunded, payment status
not applied). The rest of the partition moved on. **Ticket**, but each one is a real order.

## Check

1. Which topic and how many:
   ```bash
   infra/k8s/promq 'sum by (topic) (increase(kafka_topic_partition_current_offset{topic=~".*-dlt"}[1h]))'
   ```
2. Why: the consumer logged it. Loki
   `{namespace="kirana"} |= "Dead-lettered"`
   → `Dead-lettered orders.v1 p1@123 (key 4567) to orders.v1-dlt: <exception>`. The key is the
   order id. The record's headers also carry the exception (Kafka UI http://localhost:8085 →
   topic `orders.v1-dlt` → message headers).
3. The original attempt's trace: the record kept its `traceparent`; search Loki for the order id
   (`| order_id = "4567"`) and open the trace from a log line.

## Causes → fix

| Cause | How you know | Fix |
|---|---|---|
| A dependency was down longer than the 4 tries | the exception is a timeout / unavailable; others around it succeeded later | fix the dependency, then re-drive |
| Poison message (bad JSON, unknown type) | `JacksonException`, `UnknownEventTypeException`, no retries | fix the producer or the consumer code; re-drive after the fix, or leave it parked |
| A bug in the consumer | the same exception for every record | fix, deploy, re-drive |

Re-drive (sends the parked records back to the original topic, once):
```bash
curl -X POST localhost/api/system/kafka/dead-letters/orders.v1-dlt/redrive -H "Authorization: Bearer <admin token>"
```
Consumers are idempotent (processed_events), so a re-driven record that already worked is a no-op.

## Related

Catalog: `kafka`, `backend-worker`. Often after KafkaConsumerLagHigh.
