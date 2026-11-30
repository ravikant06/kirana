"""
Joins a consumer group and prints which partitions it owns and every message it reads.

    python3 infra/kafka-lab/consumer.py c1             # name c1, group "group-a"
    python3 infra/kafka-lab/consumer.py c2             # same group: the partitions are split
    python3 infra/kafka-lab/consumer.py c3 group-b     # another group: gets every message too
"""
import sys

from confluent_kafka import Consumer

name = sys.argv[1]
group = sys.argv[2] if len(sys.argv) > 2 else "group-a"

consumer = Consumer({
    "bootstrap.servers": "localhost:19092,localhost:19093,localhost:19094",
    "group.id": group,
    "auto.offset.reset": "earliest",  # a new group starts from the first message
})


def on_assign(consumer, partitions):
    print(f"[{name}] I now own partitions {[p.partition for p in partitions]}")


consumer.subscribe(["lab.orders"], on_assign=on_assign)

try:
    while True:
        msg = consumer.poll(1.0)
        if msg is None or msg.error():
            continue
        print(f"[{name}] partition {msg.partition()}  offset {msg.offset()}  key={msg.key().decode() if msg.key() else None}  {msg.value().decode()}")
finally:
    consumer.close()  # leave the group, so the others take over its partitions right away
