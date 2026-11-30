"""
Sends one message per second and prints which partition each one went to.

    python3 infra/kafka-lab/producer.py              # keys: alice, bob, carol, dave
    python3 infra/kafka-lab/producer.py nokey        # no key
"""
import sys
import time

from confluent_kafka import Producer
from confluent_kafka.admin import AdminClient, NewTopic

SERVERS = "localhost:19092,localhost:19093,localhost:19094"
TOPIC = "lab.orders"

# Create the topic (first run only): 3 partitions, each copied to all 3 brokers.
try:
    admin = AdminClient({"bootstrap.servers": SERVERS})
    admin.create_topics([NewTopic(TOPIC, num_partitions=3, replication_factor=3)])[TOPIC].result()
    print(f"created topic {TOPIC} with 3 partitions")
except Exception:
    pass  # it already exists

# murmur2 = the same key hashing the Java client (our backend) uses.
producer = Producer({"bootstrap.servers": SERVERS, "partitioner": "murmur2_random"})


def on_delivery(err, msg):
    print(f"key={msg.key().decode() if msg.key() else None}  ->  partition {msg.partition()}  offset {msg.offset()}   {msg.value().decode()}")


keys = ["alice", "bob", "carol", "dave"]
n = 0
while True:
    key = None if "nokey" in sys.argv else keys[n % len(keys)]
    producer.produce(TOPIC, key=key, value=f"message {n}", on_delivery=on_delivery)
    producer.flush()  # wait until Kafka has stored it, so on_delivery prints now
    n += 1
    time.sleep(1)
