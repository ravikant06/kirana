# Roadmap

The full plan for the project, from Ravi's original brief. It describes the destination.
**Only the current stage is built.** It is planned in detail in `CLAUDE.md` when we
reach it, using this file plus the problems the code actually has at that point.

## Direction from Stage 11 on (D83)

Kirana becomes the **system an RCA agent investigates**. Ravi's goal: an AI root-cause-analysis
agent (LangGraph, RAG knowledge base, MCP tools, Slack) that is production-mappable and defensible
in senior/staff backend + AI interviews. That splits the rest of the project in two:

    Phase 1  Kirana: finish Kubernetes (B6-B8), then Stage 14 Observability (K4-K10),
             including change tracking, alerts, runbooks and an incident lab.
    Phase 2  The RCA agent (kirana-rca/), planned only when Phase 1 is done.

Parked (D83): Stage 12 (database scaling), Stage 13 (consistent hashing), Stage 11's HPA and
Kustomize (B9, B10). They don't serve the agent; they can come back later.

## Roles

- **Ravi** makes design decisions, predicts outcomes, runs everything locally, and learns
  system design. He does not write code.
- **The assistant** writes the code, proposes options with trade-offs before each real
  design choice, challenges Ravi's decisions when it disagrees, explains what happens
  internally, sets up experiments and failure scenarios, helps debug, asks senior-level
  interview questions, and keeps `docs/concepts-learned.md` up to date.

## Principle

The architecture evolves from problems:

    Problem
       ↓
    Understand why it happens
       ↓
    Try a simple solution
       ↓
    Identify its limitations
       ↓
    Introduce the next concept
       ↓
    Measure and experiment
       ↓
    Understand the trade-offs

Examples of the chains we expect:

    Concurrent inventory update → optimistic locking → high contention → pessimistic locking
    Too many DB reads → Redis cache → cache stampede → protection strategy
    Slow downstream service → timeout → retry → retry storm → circuit breaker
    Multiple application instances → duplicate scheduled job → distributed lock
    Huge database → sharding → shard rebalancing problem → consistent hashing

## Every stage answers five questions

    What problem are we solving?
    Why does it matter?
    What should be implemented?
    What should Ravi observe?
    What should Ravi be able to explain afterwards?

## Learning loop for every major concept

1. **Problem:** explain the real-world problem first.
2. **Mental model:** explain the concept simply.
3. **Tiny experiment:** the smallest possible demonstration.
4. **Implementation:** add it to the project.
5. **Break it:** intentionally create failure, concurrency, or load scenarios.
6. **Observe:** use logs, metrics, and tests to understand what happened.
7. **Trade-offs:** alternatives, and when not to use the solution.
8. **Interview explanation:** a concise senior-level explanation.

Ravi predicts the outcome before every experiment runs.

## Constraints

Do not:

- build the entire architecture upfront
- introduce technologies because they are popular
- create unnecessary microservices
- blindly follow "best practices"
- produce huge changes at once
- hide the important mechanics behind libraries
- assume something is understood because it has been used before

Do:

- challenge design decisions and ask Ravi to reason about trade-offs
- ask for predictions before experiments
- create failure scenarios and compare alternatives
- explain what happens internally
- keep the implementation production-oriented but manageable
- keep everything runnable locally
- prefer simple implementations before sophisticated ones

---

## Stage 1: Basic backend (done)

Starting point:

    Client → Spring Boot → PostgreSQL
                  └────→ MinIO (product images, never stored in Postgres)

Spring Boot project structure, REST APIs, PostgreSQL, JPA/Hibernate, entities and
relationships, validation, exception handling, unit and integration tests. User, Product,
product images, Cart, Order, OrderItem, Inventory. Product CRUD, cart, order creation,
inventory. Kept simple, with deliberate gaps (the naive order flow) for later stages.

## Stage 2: Database fundamentals

Introduce and experiment with:

- indexes
- query plans
- transactions
- ACID
- isolation levels
- dirty reads
- non-repeatable reads
- phantom reads
- connection pooling

For each concept, a small reproducible experiment. Ravi should **see** the behaviour,
not just read about it.

## Stage 3: Concurrency

Use the inventory system to create a real concurrency problem:

    Stock = 1

    User A → buys product
    User B → buys product

    Both requests execute concurrently.

Experiment with:

- race conditions
- `synchronized` code
- Java locks
- `ExecutorService`
- `ThreadPoolExecutor`
- `BlockingQueue`
- concurrent collections

Then introduce **optimistic locking** and **pessimistic locking**, and compare:

- how they work
- when they are useful
- contention
- performance
- failure behaviour
- trade-offs

## Stage 4: Redis

Introduce Redis when PostgreSQL becomes a bottleneck for frequently accessed product data.

Implement:

- cache-aside
- TTL
- cache invalidation
- eviction
- cache stampede
- cache penetration
- distributed cache

Then implement a rate limiter using Redis, and experiment with:

- fixed window
- sliding window
- token bucket

## Stage 5: Resilience

Introduce failures between services and components. Implement:

- timeout
- retry
- exponential backoff
- jitter
- circuit breaker
- bulkhead
- graceful degradation

Do not just implement them. Create failure experiments:

    Payment service becomes slow
    Payment service becomes unavailable
    Network timeout
    Repeated failures

Show how the system behaves **before and after** each resilience mechanism.

## Stage 6: Kafka

Introduce Kafka when some operations become asynchronous:

    Order Created
          ↓
        Kafka
     ┌────┼──────────┬──────────────┐
     ↓    ↓          ↓              ↓
    Payment Inventory Notification Shipping

Teach and implement:

- producers
- consumers
- topics
- partitions
- consumer groups
- offsets
- ordering
- retries
- dead-letter queues
- backpressure
- at-least-once delivery
- idempotent consumers

Create experiments demonstrating partition assignment and consumer scaling.

## Stage 7: Idempotency

Introduce a realistic duplicate payment or order scenario:

    Client
       ↓
    POST /payment
       ↓
    Payment succeeds
       ↓
    Network timeout
       ↓
    Client retries

Implement idempotency keys. Explain:

- why duplicates happen
- how idempotency works
- a database implementation
- a Redis implementation
- idempotent Kafka consumers
- limitations and trade-offs

## Stage 8: Distributed locking (skipped, D76)

Ravi skipped this stage. The jobs it would protect run in a single worker pod instead (D79).
Kept below for reference.

Create a scheduled or background job that can accidentally run on multiple application
instances. (Candidate from Stage 1: the cleanup of abandoned `PENDING` images.)

Then introduce:

- distributed locks
- Redis-based locking
- lock expiration
- lease renewal
- worker crash
- lock ownership
- duplicate execution

With failure experiments for each.

## Stage 9: Split into services (skipped, D77)

Ravi kept the backend as one app. The deployable parts are backend, frontend, kirana-ai,
payment-mock and warehouse-mock. Kept below for reference.

Only after the monolith is understood, gradually extract services such as:

    Product Service
    Order Service
    Inventory Service
    Payment Service
    Notification Service

Do not create unnecessary services. Explain the problems service boundaries introduce:

- network calls
- latency
- partial failures
- distributed transactions
- data ownership
- service discovery
- observability

(Expected from decision D10: layer-based packages will reveal cross-domain coupling here.)

## Stage 10: Docker

Stages 10 and 11 run as one stage. Its milestones (A1–A4, B1–B8) are planned in `CLAUDE.md`
and reported in `docs/stage-10.md`. The databases stay in docker-compose (D78). B9 (HPA) and
B10 (Kustomize) are parked (D83).

Containerize the application and infrastructure using:

- Dockerfile
- Docker images
- containers
- Docker networks
- volumes
- environment variables
- health checks
- Docker Compose

Run locally: Spring Boot, PostgreSQL, Redis, Kafka, MinIO.

Explain networking between containers. (Expected problem: presigned URLs signed for a
hostname the browser cannot resolve once the backend runs inside Docker.)

## Stage 11: Kubernetes

Only after Docker and multiple service instances are understood. Run locally with kind
or Minikube.

Teach through hands-on experiments:

- Pod
- Deployment
- Service
- Ingress
- ConfigMap
- Secret
- ReplicaSet
- readiness probe
- liveness probe
- resource requests and limits
- Horizontal Pod Autoscaler
- rolling deployment
- service discovery
- self-healing

Experiments:

    Kill a pod
      → Kubernetes recreates it

    Scale 2 replicas → 5 replicas

    Make a service unavailable

    Generate load

    Observe traffic distribution

## Stage 12: Database scaling (parked, D83)

Parked: it does not serve the RCA agent (Phase 2). The plan below stays for later.

Introduce:

- read replicas
- replication lag
- read/write splitting
- partitioning
- sharding
- hot partitions
- shard keys

Create a realistic reason for sharding. Start simple:

    customerId % N

Then demonstrate why changing N causes massive key movement.

## Stage 13: Consistent hashing (parked, D83)

Parked with Stage 12.

Implement a simplified consistent hashing system:

    addNode()
    removeNode()
    getNode(key)

Then add virtual nodes. Run experiments measuring:

    Number of keys
    Number of nodes
    Keys moved when a node is added
    Keys moved when a node is removed
    Distribution across nodes

Explain where consistent hashing is useful and where it isn't.

## Stage 14: Observability (next after B8; D83)

**The problem:** when Kirana breaks today, the evidence is scattered or missing. Logs are plain
text per process, there is no request id to follow one order across web → Kafka → worker, there
are no metrics (error rate, latency, pool saturation, consumer lag), Kubernetes events vanish
after an hour, nothing records what was deployed when, and nothing alerts. A human can't find a
root cause quickly, and neither can an agent.

**Built so the RCA agent (Phase 2) has evidence, triggers and ground truth.** Planned in detail
in `CLAUDE.md`, reported in `docs/stage-14.md`.

| # | Milestone | Introduces | The agent will use it for |
|---|---|---|---|
| K4 | Traffic generator | a pod running steady shopping traffic | normal baselines, so anomalies show |
| K5 | Structured logs + correlation | JSON logs, trace id / order id in every line, carried over Kafka headers | following one order end to end |
| K6 | Logs pipeline | Helm, Grafana Alloy → Loki, Kubernetes events kept | searching logs by pod, time, trace |
| K7 | Metrics | Micrometer → Prometheus, kube-state-metrics, custom gauges (outbox backlog, dead letters, breaker state, Kafka lag), Grafana dashboards | "what is abnormal, since when" |
| K8 | Tracing | OpenTelemetry → Tempo, traces linked from logs | latency root causes |
| K9 | Operability | alert rules, SLOs, runbooks (`docs/runbooks/`), service catalog (dependencies, runbook links) | triggers, knowledge, dependency map |
| K10 | Incident lab | inject / restore scripts with a ground-truth file each (8–10 incidents) | the eval dataset |

K1–K3 (Stage 11's B6–B8) come first: probes and limits (OOM, CrashLoop incidents), everything in
the cluster behind a Gateway, and CI with image tag = git SHA plus rollouts (the "what changed"
signal and the bad-deploy incident).

Dashboards to create: request latency, throughput, error rate, Kafka lag, database connection
pool, JVM, CPU and memory, cache hit ratio, outbox backlog, dead letters.

## Phase 2: RCA agent (after Stage 14)

A separate service, `kirana-rca/`, with its own plan written when Phase 1 is done: a tools MCP
server in the cluster (logs, metrics, Kubernetes state, GitHub), a LangGraph agent that tests
hypotheses and cites evidence, an eval harness over the incident lab, a RAG knowledge base
(runbooks, postmortems), Slack with approval-gated actions, and hardening (redaction, prompt
injection, budgets, audit). Problem definition: `kirana-rca/docs/PROBLEM.md`.
