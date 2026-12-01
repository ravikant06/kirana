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
- `docs/decisions.md`: every design decision so far (D1–D80), why, and its cost.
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

## Stages 10–11 plan (current stage): Docker and Kubernetes

Stages 1–7 are complete (D1–D71; Stage 7 summary in `docs/stage-7.md` §7e). Ravi skipped
Stage 8 (D76) and Stage 9 (D77). Ravi starts from zero in Docker and Kubernetes; the goal is
engineer-level Kubernetes. Teach one concept per milestone, starting from the simplest part
(warehouse-mock), and have Ravi type the `docker` / `kubectl` commands himself before any
shortcut tools.

Settled (Ravi):
- Five deployable parts: backend, frontend (static, nginx), kirana-ai (API + ingest worker +
  catalog consumer + setup Jobs), payment-mock, warehouse-mock (D77).
- Postgres, Kafka, Redis, MinIO, Qdrant stay in docker-compose, as managed-service stand-ins (D78).
- Backend = `backend-web` (N replicas, no jobs) + `backend-worker` (1 replica, `Recreate`,
  the 8 jobs), one image (D79).
- Today's way of running (app on the Mac, databases in compose) stays the default; config via
  env vars with `localhost` defaults; app containers behind a compose profile; one running copy
  of the app at a time (D80). Cluster: kind.

Milestones, each reported to Ravi in `docs/stage-10.md`:

Part A, Docker:
- **A1** ✅ Containers you already run: image vs container, ports, volumes, `ps/logs/exec/inspect`.
  Experiment: remove the Postgres container, then its volume. No code.
- **A2** ✅ Backend image: read the mocks' Dockerfiles, then a multi-stage Dockerfile for Spring
  Boot. Layers, build cache, image size.
- **A3** ✅ Images for the frontend (nginx) and kirana-ai (one image, several commands).
- **A4** ✅ The whole app in compose (behind a profile): container networking and DNS, "localhost"
  inside a container, env-var config, health checks, start order. Expected breakages: Kafka's
  advertised listener, MinIO presigned URL host, payment-mock's webhook URL.

Part B, Kubernetes:
- **B1** kind cluster (1 control plane + 2 workers), kubectl, namespaces; warehouse-mock as a bare
  Pod; `port-forward`; delete it. Choice: getting images in (`kind load` or a local registry).
- **B2** Deployment and ReplicaSet: self-healing, labels, scaling. Experiment: payment-mock at 2
  replicas breaks checkout (state in memory). Proposed: mocks pinned to 1, `external` namespace.
- **B3** Services and DNS; a Service pointing at the compose databases outside the cluster.
- **B4** ConfigMap and Secret for the backend.
- **B5** backend-web + backend-worker (D79). Experiment: web at 3, jobs only in the worker.
- **B6** Probes (Actuator liveness/readiness), requests/limits, JVM memory; debugging drills:
  OOMKilled, CrashLoopBackOff, ImagePullBackOff, Pending.
- **B7** Gateway API: `/` → frontend, `/api` → backend-web, `/ai` → kirana-ai; the shop works in
  the browser through the cluster.
- **B8** Rolling updates under load, graceful shutdown, `rollout undo`, Flyway with old and new
  pods on one schema.
- **B9** metrics-server + HPA with the perf scripts; kirana-ai consumers vs Kafka partitions.
- **B10** (optional) Kustomize overlays.

## Do not jump ahead

Only the stage marked current above is in scope. Later stages are described in
`docs/roadmap.md`; read them to understand where the project is going, not to build them.

Do not add caching, locking, retries, messaging, indexes beyond the schema, or new
infrastructure before the stage that introduces it. Some gaps are deliberate: they
are the problems later stages solve.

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