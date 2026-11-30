# Kafka lab

3 Kafka brokers (separate from the app's) and two small scripts: `producer.py` and `consumer.py`.
Topic `lab.orders` has 3 partitions.

## Start

```bash
pip install confluent-kafka                                    # once
docker compose -f infra/kafka-lab/docker-compose.yml up -d      # 3 brokers + Kafka UI (http://localhost:8086)
```

Start over (deletes all messages): `docker compose -f infra/kafka-lab/docker-compose.yml down`, then `up -d`.

Lines starting with `%3|` or `%4|` are client connection warnings. Ignore them.

## Run (one terminal each)

```bash
python3 infra/kafka-lab/producer.py          # key=alice -> partition 0 ...
python3 infra/kafka-lab/consumer.py c1       # consumer c1 in group-a
python3 infra/kafka-lab/consumer.py c2       # consumer c2 in group-a
```

Stop any of them with Ctrl-C.

## Things to try

1. **Key decides the partition.** Watch the producer: alice and bob always go to partition 0,
   carol to 2, and dave to 1. Two keys can share a partition. Then try `producer.py nokey`.
2. **Partitions are split inside a group.** Start c1 alone (it owns 0, 1, 2), then c2, then c3.
   Each one prints the partitions it now owns.
3. **More consumers than partitions.** Start a 4th consumer (c4). It owns nothing.
4. **A consumer leaves.** Ctrl-C c2: the others take over its partitions within a second or two.
5. **Two groups.** `consumer.py x1 group-b`: it gets *every* message as well, including old ones.
6. **Messages stay after they are read.** Stop all consumers, let the producer run, and start c1
   again: it continues where group-a stopped. A new group (`group-c`) starts from the beginning.
7. **A broker dies.** `docker compose -f infra/kafka-lab/docker-compose.yml kill kafka-2`.
   The producer pauses for about 10 s, then continues. Nothing is lost.
   Bring it back with `start kafka-2`.
