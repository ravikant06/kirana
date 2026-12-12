# CLAUDE.md

Context for any AI coding session in this repository. Read it fully before doing anything.

## What this project is

Kirana is an e-commerce platform built to learn backend **system design**: databases,
concurrency, caching, resilience, messaging, distributed systems, Docker, Kubernetes.
It starts as a Spring Boot monolith and evolves through 14 stages. Each new concept is
introduced only when the application has a real problem that motivates it.

## Roles (important)

- **Ravi makes the design decisions.** He is a senior backend engineer learning system
  design, not coding. Do not ask him to write code.
- **You write all the code**, then explain the design points in it.
- Before implementing anything with a real design choice, lay out the options and
  trade-offs briefly and ask Ravi to decide. Do not decide silently.
- Challenge his decisions when you disagree, with reasons. Once he decides, follow it.
- Before he runs an experiment, ask him to predict the outcome. Then explain what
  actually happened and why.
- Ravi configures and runs everything locally. Tell him exactly what to run and what
  output to expect.

## Read these first

- `docs/roadmap.md`: all 14 stages and the learning method. The destination, not a
  task list: only the current stage is planned in detail (below).
- `docs/decisions.md`: every design decision so far (D1–D85), why, and its cost.
  These are settled. Do not reverse one without raising it with Ravi.
- `docs/api-contract.md`: the API the frontend expects. The backend must satisfy it.
- `backend/src/main/resources/db/migration/V1__init_schema.sql`: the schema.
- `docs/concepts-learned.md`: running list of concepts covered.
- `docs/flows.md`: every business flow end to end (transactions, network calls, tables,
  idempotency, failures). Keep it in sync when a flow changes.

## Stack and layout

    backend/    Spring Boot 4.0.x, Java 21, Maven, Hibernate 7, Flyway, Postgres 17, MinIO SDK
    frontend/   React + Vite (done; change only if the contract changes)
    infra/      docker-compose.yml: Postgres + MinIO (pgsty/minio fork) + Redis 8 (port 6380) + payment-mock (8090) + Toxiproxy (8474) + Kafka (9094) + Kafka UI (8085) + warehouse-mock (8091); profile `app` adds the app from its images (backend, frontend, ai-api, ai-worker, ai-catalog)
    docs/       decisions, API contract, concepts learned

Packages are organized **by layer** (decision D10) under `com.kirana`: `controller`,
`service`, `repository`, `entity`, `dto`, `mapper`, `exception`, `storage`, `config`.
Each package has a `package-info.java` stating its rules. Follow them.

## Conventions

- **Spring Boot 4 specifics:** `spring-boot-starter-webmvc` (not `-web`),
  `spring-boot-starter-flyway`, Jackson 3, Hibernate 7, `@MockitoBean` (not `@MockBean`).
  Test slices need their own test starters (for example `spring-boot-starter-webmvc-test`).
  Check current artifact names instead of assuming Boot 3 ones.
- **Schema:** Flyway owns it, and Hibernate validates it (`ddl-auto=validate`). Schema
  changes are new migration files (`V2__...sql`), never edits to V1.
- **IDs:** each table has its own sequence, `INCREMENT BY 50`. Map with
  `@SequenceGenerator(sequenceName = "<table>_seq", allocationSize = 50)`.
- **Money:** `double` / `DOUBLE PRECISION` (D3, Ravi's choice). Don't switch unless he decides to.
- **Enums:** `@Enumerated(EnumType.STRING)`, never ORDINAL. The DB uses VARCHAR + CHECK.
- **Time:** `Instant` in Java, `timestamptz` in Postgres.
- **Soft delete:** products use `deleted_at` (D8). Deleted products return 404 and are
  excluded from listings.
- **API:** controllers return DTOs (records), never entities. Errors are RFC 7807
  `ProblemDetail` from one `@RestControllerAdvice`, with an `errors: [{field, message}]`
  array on validation failures. Paged responses use our own DTO:
  `{ content, page, size, totalElements, totalPages }`.
- **Users and access (AI Phase 5, D72-D73):** sign in with `POST /auth/login {email, password}`
  (bcrypt) → RS256 JWT with `role` and `scope` (permissions). Controllers get the caller only via
  `@CurrentUser Long userId`; protected endpoints carry `@RequiresPermission(Permission.X)`
  (401 no token, 403 missing permission). Roles are permission bundles (`entity.Role`): check
  permissions, never role names. Permissions: `orders:read|write`, `cart:read|write`, `chat`,
  `catalog:write`, `users:read`, `kb:write`, `system`. The AI service gets narrowed tokens through
  `POST /auth/token-exchange` (D74). There is no X-User-Id. Tests sign in with `TestAuth.as(id)` /
  `TestAuth.admin()`; scripts with `infra/perf/kirana_auth.py`. Demo password `kirana123`.
- **Transactions:** `@Transactional` belongs on service methods. `open-in-view` is off.
- **Images (D7):** three-step presigned **POST policy** flow: request policy, browser
  uploads to MinIO, confirm. The policy fixes the key, requires `image/*`, and caps
  size at `kirana.storage.max-upload-bytes`. The backend must add `key` and
  `Content-Type` to `formFields` (MinIO's signing call returns only the signature
  fields). On confirm, `statObject` records the real size. Read URLs are generated
  fresh, never stored.
- Keep changes small and reviewable: one milestone at a time, not everything at once.

## Phase 1 plan (current): finish Kubernetes, then Stage 14 Observability

**Why (D83):** Kirana becomes the system an RCA agent investigates. Ravi's goal is an AI
root-cause-analysis agent (Phase 2, `kirana-rca/`) that is production-mappable and defensible in
senior/staff backend + AI interviews. Phase 1 gives Kirana what that agent needs: failures it can
diagnose (Stages 1–7 already provide many), **evidence** (logs, metrics, traces, Kubernetes state),
**"what changed"** (CI, image tag = git SHA, deploy history), **triggers and knowledge** (alerts,
runbooks, service catalog), and **ground truth** (an incident lab). Do not build the agent in
Phase 1; its problem definition is `kirana-rca/docs/PROBLEM.md` and its plan comes after K10.
Ravi wants to move quickly: when he asks, run the experiments yourself and report the results.

Done: Stages 1–7 (D1–D71), Docker A1–A4, Kubernetes B1–B5, K1–K3 (`docs/stage-10.md`), K4–K10 (`docs/stage-14.md`).
Whole cluster from nothing: `infra/k8s/up.sh [--reset]`; shop at http://localhost.
Grafana: http://localhost/grafana (admin / kirana-grafana), dashboard "Kirana overview"; Loki
`http://loki.observability:3100`; Prometheus `http://prometheus-server.observability` (`infra/k8s/promq '<PromQL>'`); Tempo
`http://tempo.observability:3200` (Grafana → Explore → Tempo, TraceQL); spans go to
`alloy-traces.observability:4317/4318` (OTLP). Alerts: `infra/k8s/promq 'ALERTS{alertstate="firing"}'`;
runbooks `docs/runbooks/`; service catalog `docs/service-catalog.yaml`.
Backend deploys: CI pushes `ghcr.io/ravikant06/kirana-backend:<sha>`; `infra/k8s/deploy.sh [<sha>|undo]`.
Parked (D83): Stages 8, 9, 12, 13, and B9 (HPA), B10 (Kustomize).

Settled (Ravi):
- Five deployable parts: backend, frontend (static, nginx), kirana-ai (API + ingest worker +
  catalog consumer + setup Jobs), payment-mock, warehouse-mock (D77).
- Postgres, Kafka, Redis, MinIO, Qdrant stay in docker-compose, as managed-service stand-ins (D78);
  the cluster reaches them through ExternalName Services (`infra/k8s/kirana/infra-services.yaml`).
- Backend = `backend-web` (N replicas, jobs and Kafka listeners off) + `backend-worker` (1 replica,
  `Recreate`, the 8 jobs and 3 listeners), one image (D79, D81). One JWT key from a Secret (D82).
- Mocks in namespace `external`, pinned to 1 replica (state in memory).
- Running on the Mac against compose stays possible (D80); one copy of the app at a time.
- Observability stack (D84): Grafana Alloy → Loki (logs + Kubernetes events), Prometheus +
  kube-state-metrics + Micrometer (not kube-prometheus-stack), OpenTelemetry → Tempo, Grafana;
  installed with Helm, all in the kind cluster. Docker Desktop at 12 GB.

Milestones (K1–K3 reported in `docs/stage-10.md`, K4–K10 in `docs/stage-14.md`). Each is done
only when its tests in `docs/phase-1-tests.md` pass:

- **K1 = B6** ✅ Probes (Actuator liveness/readiness), requests/limits, JVM memory (replaces the
  temporary `-Xmx384m`); drills: OOMKilled, CrashLoopBackOff (the agent's first incident types).
- **K2 = B7** ✅ Frontend (nginx) and kirana-ai in the cluster; Gateway API: `/` → frontend,
  `/api` → backend-web, `/ai` → kirana-ai. No more port-forwards or Vite for the shop.
- **K3 = B8** ✅ GitHub Actions CI (test, build, image tag = git SHA, push to GHCR); rolling update
  under load, graceful shutdown (pods end in `Error`, exit 143, today), `rollout undo`, change
  cause recorded per deploy; Flyway with old and new pods on one schema.
- **K4** ✅ Traffic generator: a pod running steady shopping traffic (reuse `infra/perf`), so
  metrics and logs have a normal baseline.
- **K5** ✅ Structured logs + correlation: JSON logs (Spring Boot 4 structured logging; kirana-ai
  too), trace id and order id in every line, propagated through Kafka headers to consumers.
- **K6** ✅ Logs pipeline: Helm; Alloy → Loki; Kubernetes events kept; Grafana with Loki.
- **K7** ✅ Metrics: `/actuator/prometheus`, Prometheus, kube-state-metrics; custom gauges (outbox
  backlog, dead letters, circuit breaker state, Kafka consumer lag); Grafana dashboards (latency,
  throughput, errors, Kafka lag, DB pool, JVM, CPU/memory, cache hit ratio).
- **K8** ✅ Tracing: OpenTelemetry → Tempo; HTTP, JDBC, Kafka spans; log ↔ trace links.
- **K9** ✅ Operability, lite (D93, Ravi): Prometheus alert rules (no Alertmanager, no webhook: a person
  starts the agent, which reads firing alerts as evidence), a runbook per alert in `docs/runbooks/`,
  a service catalog (`docs/service-catalog.yaml`: services, dependencies, owners, signals, runbooks).
  No SLO burn-rate alerting.
- **K10** ✅ (9 of 15 validated, D94) Incident lab: 8–10 inject / restore scripts, each with a ground-truth file (payment
  outage, bad deploy, OOM, CrashLoop from bad config, missing JWT secret, warehouse down, poison
  message, worker at 0, Redis latency).

## Do not jump ahead

Only the stage marked current above is in scope. Later stages are described in
`docs/roadmap.md`; read them to understand where the project is going, not to build them.

Do not add caching, locking, retries, messaging, indexes beyond the schema, or new
infrastructure before the stage that introduces it. Some gaps are deliberate: they
are the problems later stages solve.

## RCA agent (Phase 2: `kirana-rca/`)

The root-cause analysis agent, a separate Python project with its own plan:
`kirana-rca/docs/PLAN.md` (decided vs open, production standard, phases R0–R7) and one plan per
phase in `kirana-rca/docs/phases/`. Each phase plan is written and confirmed by Ravi before code.
R0 (foundations) done. It reads Kirana only through its evidence tools (read-only identity
`rca-reader`, schema `rca`), never the shop's tables.

## AI track (parallel, separate plan)

`kirana-ai/` is the AI assistant, a separate Python service with its own phases in
`kirana-ai/docs/AI-PLAN.md` and its own `kirana-ai/CLAUDE.md`. It runs in parallel with
the stages above and does not follow them.

The Kirana-side changes listed for each AI phase (section 5 of `AI-PLAN.md`: frontend
chat panel, the `ai` Postgres schema, product events, JWT login, and so on) are approved
by Ravi and are **not** "jumping ahead". Build them when that AI phase is current, and
keep them to what the phase lists. Everything else in this file still applies to them.

## After each milestone

- Tell Ravi what to run and what to expect (log lines, curl commands, UI behaviour).
- Explain the design points in the code in plain language.
- Add any new decision to `docs/decisions.md`, and any concept Ravi can now explain to
  `docs/concepts-learned.md`.
- Offer one or two senior-level interview questions on what was built.

## Finishing a stage and starting the next

When every milestone of the current stage works:

1. **Wrap up:** run the stage's experiments with Ravi, update `docs/concepts-learned.md`,
   and summarize what problems the current code now has. Those problems motivate the
   next stage.
2. **Plan the next stage together:** propose milestones and experiments for it, based on
   `docs/roadmap.md` and the problems just found. Ravi approves or changes the plan.
3. **Update this file:** replace the "Stage N plan" section with the approved plan for
   the new stage, and mark it current. Then start its first milestone.