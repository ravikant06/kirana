#!/usr/bin/env bash
# A record that isn't valid JSON lands on orders.v1, sent by something that isn't Kirana's relay
# (a hand-run script / a new producer): no event-id, no traceparent header.
printf '777777|{"type":"OrderPaid","orderId":777777,"total":\n' | docker exec -i kirana-kafka-1 \
  /opt/kafka/bin/kafka-console-producer.sh --bootstrap-server localhost:9092 --topic orders.v1 \
  --property parse.key=true --property key.separator='|' 2>/dev/null
