# Stages 10–11: Docker and Kubernetes — implementation log

One section per milestone: what was built or run, which idea it teaches, the commands, and
what happened. Plan and decisions: `CLAUDE.md` (Stages 10–11 plan), D76–D80.

---

## 0. Where this stage starts

Kirana runs in two halves today:

```
Your Mac (no container)               Docker (infra/docker-compose.yml)
─────────────────────────             ───────────────────────────────
backend    (mvn spring-boot:run)  ──→ postgres, redis, kafka, minio, qdrant
frontend   (npm run dev)              payment-mock, warehouse-mock
kirana-ai  (python)                   toxiproxy, kafka-ui
```

The databases already run in containers made from other people's images (`postgres:17`,
`apache/kafka`). Only the two mocks are built from this repo. The goal is to run Kirana's own
five parts (backend, frontend, kirana-ai, payment-mock, warehouse-mock) in a Kubernetes
cluster, while the databases stay in compose as stand-ins for managed cloud services (D78).

Why Docker first: Kubernetes runs **images**, and Docker builds them. kind's nodes are themselves
Docker containers. And most Kubernetes ideas are Docker ideas with a manager on top:

| Docker (Part A) | Kubernetes (Part B) |
|---|---|
| container | runs inside a Pod |
| `docker run` by hand | Deployment: "keep N running" |
| a compose service name (`postgres`) | Service + DNS name |
| `ports:` | Service ports, `port-forward`, Gateway |
| `environment:` | ConfigMap / Secret |
| `healthcheck:` | readiness / liveness probes |
| `docker logs` / `exec` | `kubectl logs` / `exec` |

The one rule while learning (D80): **one running copy of the app at a time.** Every mode shares
one Postgres, Kafka and Redis; two copies would run the scheduled jobs twice and split the
Kafka consumer groups.

---

## A1. The containers you already run

**Idea:** an **image** is a frozen package (a program plus everything it needs), like a Java
class. A **container** is a running copy made from an image, like an object. Many containers
can come from one image.

Stop the backend, frontend and kirana-ai on the Mac first.

### Look around

```bash
cd ~/Projects/kirana/infra
docker compose ps            # running containers and their ports
docker images                # the images they were made from
docker volume ls             # disks Docker keeps outside containers
docker compose logs --tail 10 postgres
docker exec -it kirana-postgres-1 psql -U kirana -c "select count(*) from products;"
```

`0.0.0.0:5432->5432/tcp` in the PORTS column means port 5432 on the Mac is forwarded into the
container. That is why the backend's `localhost:5432` works today.

### Experiments (predict first)

**P1.** Delete the Postgres container and create a new one. Are the products still there?

```bash
docker compose rm -sf postgres
docker compose up -d postgres
docker exec -it kirana-postgres-1 psql -U kirana -c "select count(*) from products;"
```

**P2.** Restart Redis. Are the cached keys still there?

```bash
docker exec kirana-redis-1 redis-cli dbsize
docker compose restart redis
docker exec kirana-redis-1 redis-cli dbsize
```

**P3.** Write a file inside a throwaway container, delete it, start a new one from the same
image. Is the file there?

```bash
docker run --name scratch alpine sh -c "echo hello > /note.txt && cat /note.txt"
docker rm scratch
docker run --rm alpine cat /note.txt
```

### What happens and why

(Skipped hands-on to move faster; a dummy product, id 1, was inserted with SQL for P1.)

- **P1: the products survive.** Postgres keeps its files in `/var/lib/postgresql/data`, and
  compose mounts the **volume** `kirana_pgdata` there. A volume lives outside the container:
  deleting the container deletes its own files, not the volume. The new container mounts the same
  volume and finds the data. (`docker compose down -v` would delete the volume too.)
- **P2: the keys are gone.** Kirana's Redis keeps data only in memory (`--save ""
  --appendonly no`, no volume). A restart is a new process with empty memory. That's on purpose:
  everything in Redis can be rebuilt from Postgres (cache-aside, Stage 4).
- **P3: the file is gone.** Every container starts from the image's frozen files plus its own
  thin writable layer. `docker rm` deletes that layer. A new container gets a fresh one.

**The rule this gives:** a container's own disk is temporary. Anything that must survive goes
in a volume (Docker) or a database. In Kubernetes the same rule makes pods replaceable at any
moment.

---

## A2. The backend's own image

**Built:** `backend/Dockerfile` and `backend/.dockerignore`.

```bash
docker build -t kirana-backend:dev backend/
```

### What is in the Dockerfile

A **multi-stage** build: three `FROM` lines, and only the last becomes the image.

```
stage 1 "build"    maven + JDK 21   pom → download deps → src → mvn package → application.jar
stage 2 "extract"  JRE 21           split the jar into 4 folders (layers)
stage 3 (image)    JRE 21           copy the 4 folders, run as user "kirana"
```

- **Why multi-stage:** Maven, the JDK and the source code are needed to build, not to run. The
  final image holds only the JRE and the app.
- **Layers and the cache:** every instruction makes a layer, and Docker reuses a layer if its
  inputs didn't change. The pom is copied before the source, so a Java-only change skips
  dependency resolution. In stage 3 the libraries (~100 MB, rarely change) are one layer and
  our own classes (small, change every build) are the last one. A code change re-builds and
  re-ships only that last layer.
- **Cache mount** (`--mount=type=cache,target=/root/.m2`): Maven's download folder survives
  between builds without becoming part of any image.
- **Tests are skipped in the image build:** they use Testcontainers, which needs a Docker daemon
  the build step doesn't have. `mvn test` on the Mac runs them.
- **Non-root user** (`USER kirana`): an exploited app isn't root inside the container.
- **`-XX:MaxRAMPercentage=75`:** the JVM sizes its heap from the container's memory limit.
  Matters in B6, when Kubernetes sets one.
- **`EXPOSE 8080` is documentation.** Publishing the port is `-p 8080:8080`.
- **`.dockerignore`** keeps `target/`, `logs/` and especially `.env` (real Razorpay keys) out of
  the build context, so they can never be copied into the image.

First build: ~2.5 min (downloads). Image: 691 MB (the JRE base is most of it).

### Running it

Stop the backend on the Mac first (one copy at a time, D80).

```bash
docker run --rm --name kirana-backend -p 8080:8080 --network kirana_default \
  -e DB_HOST=postgres \
  -e REDIS_HOST=redis -e REDIS_PORT=6379 \
  -e KAFKA_BOOTSTRAP_SERVERS=kafka:9092 \
  -e STORAGE_API_ENDPOINT=http://minio:9000 \
  -e PAYMENT_MOCK_URL=http://payment-mock:8090 \
  -e WAREHOUSE_URL=http://warehouse-mock:8091 \
  kirana-backend:dev
```

- `--network kirana_default` puts the container on compose's network, where every service is
  reachable by its **name** (`postgres`, `kafka`, ...). Docker runs a small DNS server for that.
- Inside the container `localhost` is the container itself, so every address changes from
  `localhost:<Mac port>` to `<service name>:<container port>`. Redis is `redis:6379`, not 6380:
  6380 exists only on the Mac.
- Kafka is `kafka:9092`, the listener meant for containers. `localhost:9094` would connect, then
  be told by the broker to use `localhost:9094`, which is the container itself (A4).
- `STORAGE_ENDPOINT` stays `http://localhost:9000`: that's the address the **browser** uses for
  signed image URLs, and the browser runs on the Mac.
- Nothing else changed: same jar, same code. Only the environment variables.

Expect `Started KiranaApplication in … seconds`, then:

```bash
curl localhost:8080/actuator/health     # "status":"UP", with db and redis components
curl localhost:8080/products            # Dummy Tea 250g
```

Stop it with Ctrl+C (`--rm` deletes the container on exit).

### Open problem found (for B5)

The JWT signing key is generated in memory at startup (`TokenService`). One process: fine.
Three pods: each has its own key, so a token signed by pod A gets 401 on pod B. Fix in B5: one
key for all pods, from a Kubernetes Secret.

---

## A3. Images for the frontend and kirana-ai

**Built:** `frontend/Dockerfile`, `frontend/nginx.conf.template`, `frontend/.dockerignore`,
`kirana-ai/Dockerfile`, `kirana-ai/.dockerignore`.

```bash
docker build -t kirana-frontend:dev frontend/     # ~25 s, 76 MB
docker build -t kirana-ai:dev kirana-ai/          # ~70 s, 754 MB
```

Every Kirana part now has an image:

| Part | Image | Size | What's inside |
|---|---|---|---|
| backend | `kirana-backend:dev` | 691 MB | JRE 21 + the Spring Boot app |
| frontend | `kirana-frontend:dev` | 76 MB | nginx + the built React files |
| kirana-ai | `kirana-ai:dev` | 754 MB | Python 3.12 + dependencies + our code |
| payment-mock | `kirana-payment-mock` | 240 MB | built by compose (already existed) |
| warehouse-mock | `kirana-warehouse-mock` | 240 MB | built by compose (already existed) |

### Frontend: Node builds, nginx serves

On the Mac, `npm run dev` starts Vite, which serves the app **and** forwards `/api` → backend and
`/ai` → kirana-ai (`vite.config.js`). Vite is a development tool. In the image:

- **Stage 1 (Node)** runs `npm run build`, which turns the React code into plain files (`dist/`:
  one HTML file, JS, CSS).
- **Stage 2 (nginx)** serves those files and does the forwarding Vite did
  (`nginx.conf.template`). Same paths, so the frontend code didn't change.
- Where `/api` and `/ai` go comes from `BACKEND_URL` and `AI_URL`, filled into the nginx config
  when the container starts. Defaults point at the Mac (`host.docker.internal`); compose and
  Kubernetes will set service names.
- `/ai` has buffering off: the chat answer streams (Server-Sent Events), and a buffering proxy
  would hold the whole answer and send it at the end.

Why 76 MB: the image holds no Node at all. Node was only needed to build.

### kirana-ai: one image, several processes

kirana-ai runs as three long-lived processes plus one-off commands. They share all their code,
so they share one image; the **command** decides which one a container runs:

```bash
docker run kirana-ai:dev                                  # the API (default)
docker run kirana-ai:dev python -m kirana_ai.worker       # ingest worker
docker run kirana-ai:dev python -m kirana_ai.catalog      # catalog consumer
docker run kirana-ai:dev python -m kirana_ai.cli seed-kb  # a one-off command, then exits
```

In Kubernetes this becomes 3 Deployments and some Jobs from one image.

- Dependencies are read from `pyproject.toml` and installed **before** the code is copied, so a
  code change doesn't reinstall them (same layer idea as the backend).
- The code runs from `/app` as it is, not installed as a package: `config.py` finds
  `pricing.yaml` next to the `kirana_ai` folder.
- `.env` (the Gemini key) is excluded. Secrets are passed when a container starts
  (`--env-file kirana-ai/.env`), and in Kubernetes from a Secret. An image may be shared or pushed
  to a registry; anything inside it should be treated as public.

### Checked

Frontend container on port 18081: the page loads, `/api/products` through nginx → 200.
kirana-ai: every entry point imports, `pricing.yaml` found, runs as uid 10001.

### Try it

```bash
docker run --rm -p 8081:80 kirana-frontend:dev
# open http://localhost:8081 : the shop, served by nginx in a container,
# talking to whatever backend answers on the Mac's port 8080
```

---

## A4. The whole app in compose

**Changed:** `infra/docker-compose.yml`: five app services behind the profile `app`.
No app code changed.

```bash
cd infra
docker compose up -d                   # infra only: exactly as before (D80)
docker compose --profile app up -d     # infra + the app from images (~20 s)
docker compose --profile app ps        # what's running
docker compose --profile app down      # stop the app containers (and the infra)
docker compose --profile app build     # rebuild the app images after code changes
```

| Service | Image | Port on the Mac | Waits for |
|---|---|---|---|
| backend | `kirana-backend:dev` | 8080 | postgres, redis healthy; kafka started |
| ai-api | `kirana-ai:dev` | 8000 | postgres, backend healthy |
| ai-worker | `kirana-ai:dev` + `python -m kirana_ai.worker` | – | same |
| ai-catalog | `kirana-ai:dev` + `python -m kirana_ai.catalog` | – | same |
| frontend | `kirana-frontend:dev` | 5173 | backend, ai-api healthy |

The shop is at **http://localhost:5173**, the same address as Vite, now served by nginx.

### The ideas in the file

- **Service names are addresses.** Compose puts every container on one network (`kirana_default`)
  with a DNS server: `postgres`, `kafka`, `backend` resolve to the right container. The file
  only swaps each `localhost` default for a name (`DB_HOST: postgres`, `KIRANA_API_URL:
  http://backend:8080`, nginx's `BACKEND_URL: http://backend:8080`). Kubernetes Services (B3) do
  the same thing.
- **Two addresses for one thing.** MinIO is `minio:9000` for the containers but
  `http://localhost:9000` for the browser, which runs on the Mac (`STORAGE_ENDPOINT`,
  `MINIO_PUBLIC_URL`). Same for ports: Redis is `redis:6379` inside, `localhost:6380` on the Mac.
- **Start order with health checks.** `depends_on: condition: service_healthy` waits until the
  backend answers `/actuator/health` before kirana-ai starts, and until both are healthy before
  nginx starts (nginx looks the names up once, at start). Seen on start:
  backend Healthy → ai-api Healthy → frontend Started.
- **Profiles.** Services with `profiles: [app]` start only when the profile is asked for, so the
  default command is unchanged.
- **One image, three containers.** The kirana-ai settings are written once (`x-kirana-ai`, a YAML
  anchor) and reused; each service only adds its `command`.
- **Secrets at start, not in the image.** `env_file: ../kirana-ai/.env` (Gemini key) and
  `../backend/.env` (Razorpay keys, optional) are read when the container starts.
- **The one-copy rule is enforced by ports.** The containers publish 8080, 5173 and 8000, like
  the Mac processes, so starting both fails with "port is already allocated". (The two AI
  consumers publish no port: stop the Mac ones yourself.)
- **`restart: unless-stopped`.** If a container crashes, Docker starts it again. Kubernetes'
  version of this (B2) also replaces it on another node and keeps a set number of copies.

### One-off commands from the same image

```bash
docker compose run --rm ai-api alembic upgrade head                   # AI tables
docker compose run --rm ai-api python -m kirana_ai.cli kafka-setup    # topics, bucket, MinIO rule
docker compose run --rm ai-api python -m kirana_ai.cli seed-kb        # upload the seed policies
```

`run` starts a fresh container with the service's settings, runs one command, and `--rm` deletes
it when the command ends. In Kubernetes this is a **Job**.

### Tested end to end (through http://localhost:5173)

Login → product list → add to cart → place order (order 1 CREATED) → `OrderPlaced` published by
the relay to `orders.v1` → both AI consumers joined their groups on `kafka:9092` → chat streamed
an answer with live product prices.

### Found on the way

- **The `ai` schema and `kirana_ai` role were missing.** The Postgres data had been recreated
  and the AI's one-time setup (`infra/seed/ai-schema.sql` + Alembic) hadn't run since. The chat
  answered 503 "Database busy". Not a container problem: the Mac version would fail the same
  way, because `/health` doesn't check the database. Fixed by running the setup with the image
  (above).
- **The knowledge base is empty** (no `kirana_kb` collection in Qdrant), so policy questions find
  nothing. Fix: the `kafka-setup` and `seed-kb` commands above.
- **The expected breakages didn't happen.** Kafka already had a listener for containers
  (`kafka:9092`), MinIO already had separate browser and API endpoints, and payment-mock's
  webhook (`host.docker.internal:8080`) reaches the backend container through its published
  port. Earlier stages had already split "address I call" from "address the browser uses".

### infra.py knows about containers

`infra/infra.py` now handles both ways of running the app (backend, frontend, ai-api, ai-worker,
ai-catalog; group `app`):

```bash
python3 infra/infra.py status                     # WHERE: host (Mac) | docker | both (an error)
python3 infra/infra.py start app --docker         # the app from its images
python3 infra/infra.py restart backend --docker   # rebuild the image from current code, recreate
python3 infra/infra.py restart backend            # restart it where it runs now
python3 infra/infra.py stop app                   # stop it wherever it runs
python3 infra/infra.py logs backend               # container log or Mac log, whichever runs
```

`start` refuses a second copy (Mac and container at once, D80). The old status bug is fixed:
with a container on 8080, `lsof` finds Docker's port forwarder (`com.docker.backend`), which
`infra.py` used to report as the Mac backend. Docker's processes are now skipped, and the
container's state is read from `docker compose ps`.
