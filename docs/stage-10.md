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

---

## B1. A cluster and your first Pod

**Built:** `infra/k8s/kind-config.yaml` (the cluster), `infra/k8s/warehouse-mock-pod.yaml` (a Pod).
Images get into the cluster with `kind load` (Ravi's choice; a local registry is the alternative).

### The picture

```
Your Mac → Docker Desktop
             ├── compose containers (postgres, kafka, ...)          unchanged
             └── kind cluster "kirana" = 3 containers acting as machines
                   ├── kirana-control-plane   the brain: API server, etcd, scheduler, controllers
                   ├── kirana-worker          ┐ pods run here
                   └── kirana-worker2         ┘
kubectl (on the Mac) ──talks to──→ the API server. Never to the nodes directly.
```

### Steps

```bash
# 1. Create the cluster (~1 min). kubectl is switched to it (context "kind-kirana").
kind create cluster --config infra/k8s/kind-config.yaml
docker ps --format '{{.Names}}' | grep kirana-        # the 3 node containers

# 2. Look at it
kubectl get nodes                                     # 3 nodes, STATUS Ready
kubectl get pods -A                                   # Kubernetes' own pods (namespace kube-system)

# 3. A namespace for Kirana
kubectl create namespace kirana

# 4. Copy the image from the Mac's Docker into every node
kind load docker-image kirana-warehouse-mock:latest --name kirana

# 5. Run the Pod
kubectl apply -f infra/k8s/warehouse-mock-pod.yaml
kubectl get pods -n kirana -o wide                    # STATUS Running, NODE kirana-worker(2)

# 6. Inspect it
kubectl describe pod warehouse-mock -n kirana         # read "Events" at the bottom
kubectl logs warehouse-mock -n kirana

# 7. Reach it from the Mac (keeps running; Ctrl+C to stop)
kubectl port-forward -n kirana pod/warehouse-mock 18091:8091
curl localhost:18091/health                           # (other terminal)

# 8. Delete it
kubectl delete pod warehouse-mock -n kirana
kubectl get pods -n kirana
```

What `kubectl get pods -A` shows in `kube-system`: `kube-apiserver`, `etcd`, `kube-scheduler`,
`kube-controller-manager` (the brain, on the control-plane node), and on every node `kube-proxy`
(Service networking, B3) and `kindnet` (pod network). `coredns` is the cluster's DNS (B3).

### Predict first

1. After step 1, how many new containers are in `docker ps`?
2. After step 8, does Kubernetes bring the Pod back?

### Optional: break it

Change `image:` to `kirana-warehouse-mock:nope`, apply, and run `kubectl get pods -n kirana` a few
times. Then `describe` and read the Events. Delete it afterwards.

### What happened

- Step 1 added **3** containers: one per entry in `nodes:`. A kind "machine" is just a container.
- Step 8: the Pod is **gone for good**. Nobody asked Kubernetes to keep one running; a bare Pod is
  "run this once". The cluster, nodes and namespace stay. Keeping N copies alive is a
  **Deployment's** job (B2).
- `kubectl` only ever talks to the API server; its address and credentials live in
  `~/.kube/config` (context `kind-kirana`, written by `kind create cluster`).
- UI for watching: Headlamp (desktop, reads `~/.kube/config`); k9s later.

### Cleanup (any time)

```bash
kind delete cluster --name kirana     # the 3 node containers are gone; compose is untouched
```

## B2. Deployments: keeping pods alive

**Built:** `infra/k8s/namespaces.yaml` (`kirana`, `external`), `infra/k8s/external/warehouse-mock.yaml`,
`infra/k8s/external/payment-mock.yaml`. Decision (Ravi): the mocks live in namespace **`external`**:
they play other companies, so they sit outside Kirana's namespace.

### The picture

```
Deployment warehouse-mock        "I want 1 pod like this template"
  └── ReplicaSet warehouse-mock-7d9f...      counts pods with label app=warehouse-mock; fixes the count
        └── Pod warehouse-mock-7d9f...-x2k4p made from the template; random suffix, label is its identity
```

A controller loop in the control plane compares **desired** (replicas: 1) with **actual** (pods
running) all the time, and acts on the difference. That loop is Kubernetes' core idea.

### Steps

```bash
# 1. Namespaces, and the payment-mock image into the nodes (warehouse-mock's is there from B1)
kubectl apply -f infra/k8s/namespaces.yaml
kind load docker-image kirana-payment-mock:latest --name kirana

# 2. warehouse-mock as a Deployment
kubectl apply -f infra/k8s/external/warehouse-mock.yaml
kubectl get deploy,rs,pods -n external            # the three layers, names chained

# 3. Self-healing (second terminal: kubectl get pods -n external -w   watches live)
kubectl delete pod -n external -l app=warehouse-mock
kubectl get pods -n external                      # a NEW pod, new name, AGE a few seconds

# 4. Scaling and labels
kubectl scale deployment warehouse-mock -n external --replicas=3
kubectl get pods -n external -o wide --show-labels   # which NODE did each land on?
kubectl scale deployment warehouse-mock -n external --replicas=1   # which pods go?

# 5. The experiment: payment-mock at 2 replicas
kubectl apply -f infra/k8s/external/payment-mock.yaml
kubectl scale deployment payment-mock -n external --replicas=2
kubectl get pods -n external -l app=payment-mock
A=$(kubectl get pods -n external -l app=payment-mock -o jsonpath='{.items[0].metadata.name}')
B=$(kubectl get pods -n external -l app=payment-mock -o jsonpath='{.items[1].metadata.name}')
kubectl port-forward -n external pod/$A 18090:8090 &     # pod A on 18090
kubectl port-forward -n external pod/$B 18190:8090 &     # pod B on 18190

AUTH=rzp_test_kiranamock:kirana-mock-secret
curl -s -u $AUTH -H 'Content-Type: application/json' -d '{"amount":12000}' localhost:18090/v1/orders
#   copy the "id" (order_...) from the answer
curl -s -u $AUTH localhost:18090/v1/orders/<id>     # ask pod A
curl -s -u $AUTH localhost:18190/v1/orders/<id>     # ask pod B

# 6. Back to 1, stop the port-forwards
kubectl scale deployment payment-mock -n external --replicas=1
kill %1 %2
```

Leave both Deployments running: B3 puts Services in front of them.

### Predict first

1. Step 3: same pod name, or a new one?
2. Step 4: with 3 replicas and 2 workers, where do they land? Scaling back to 1: which survive?
3. Step 5: what does pod B answer for the order pod A created? What would that do to a real
   checkout if the backend's calls were spread over both pods (which a Service does, B3)?
4. Bonus: delete the **ReplicaSet** (`kubectl delete rs -n external -l app=warehouse-mock`).
   What happens to the pods, and does anything come back?

### What happened

- Step 3: the deleted pod came back with a **new name**. The ReplicaSet saw 0 of 1 and made a new
  pod from the template; pods are cattle, never "repaired", only replaced.
- Step 4: 3 replicas spread over both workers (the scheduler spreads pods with the same labels).
  Scaling back to 1 kept the **oldest** pod (`...5tn2r`, 9 h); the newest are removed first.
- Step 5: pod A returned the order, pod B `404 The id provided does not exist`. Two pods = two
  separate memories. First attempt looked like "B returns nothing": the curl went to 18091 (no
  port-forward there) and `-s` hid the connection error. Use `-i` to see the status line.
- `docker ps` still lists `kirana-warehouse-mock-1`: that is the **compose** copy (the backend still
  calls it on localhost:8091). Pods never show in `docker ps`; they run inside the node containers
  (`docker exec kirana-worker crictl ps`).
- **Rule:** only stateless pods can be replicated. State goes outside (Postgres, Redis). Hence mocks
  at 1, and the backend's in-memory JWT key moves to a Secret before it scales (B5).

## B3. Services and DNS

**Built:** a Service in each mock's file (`infra/k8s/external/*.yaml`), `infra/k8s/kirana/infra-services.yaml`
(ExternalName aliases for the compose infrastructure), and a third Kafka listener in
`infra/docker-compose.yml` (`CLUSTER`, port 9095, advertised as `host.docker.internal:9095`).
Decision (Ravi): the cluster reaches compose through **ExternalName → host.docker.internal**, the way a
real cluster reaches a managed database through a DNS name.

### The picture

```
pod in kirana ──"payment-mock.external:8090"──→ CoreDNS → Service IP (stable) → one of the pods with app=payment-mock
pod in kirana ──"postgres:5432"──→ CoreDNS → CNAME host.docker.internal → the Mac → compose's Postgres
```

- **ClusterIP Service:** a fixed virtual IP + DNS name in front of every pod matching a label. Pods
  change; the Service doesn't. `kube-proxy` on every node turns the virtual IP into a real pod IP.
- **DNS names:** `<service>` (same namespace), `<service>.<namespace>` (any namespace),
  `<service>.<namespace>.svc.cluster.local` (full).
- **ExternalName:** no pods, no IP, just a DNS alias. It can't remap ports: use the port compose
  publishes on the Mac (Redis 6380, Qdrant 6335).

### Steps

```bash
# 1. Services
kubectl apply -f infra/k8s/external/ -f infra/k8s/kirana/
kubectl get svc -n external                  # CLUSTER-IP for each mock
kubectl get svc -n kirana                    # TYPE ExternalName, EXTERNAL-IP host.docker.internal
kubectl get endpointslices -n external       # the pod IPs behind each Service

# 2. A throwaway pod to call things from (alpine + curl + busybox tools; deleted on exit)
kubectl run tmp -n kirana --rm -it --restart=Never --image=curlimages/curl:8.11.1 -- sh
#   inside it:
nslookup payment-mock.external               # the Service's IP
curl -s payment-mock.external:8090/health
curl -s payment-mock:8090/health             # fails: short name = same namespace (kirana) only
nslookup postgres                            # CNAME host.docker.internal
nc -zv postgres 5432                         # open
nc -zv redis 6380                            # open
exit

# 3. The name survives the pod (second terminal: kubectl get endpointslices -n external -w)
kubectl delete pod -n external -l app=payment-mock
kubectl get pods -n external -o wide         # new pod, new IP; the Service IP did not change

# 4. Load spreading breaks in-memory state
kubectl scale deployment payment-mock -n external --replicas=2
kubectl run tmp -n kirana --rm -it --restart=Never --image=curlimages/curl:8.11.1 -- sh
#   inside it:
AUTH=rzp_test_kiranamock:kirana-mock-secret
curl -s -u $AUTH -H 'Content-Type: application/json' -d '{"amount":12000}' payment-mock.external:8090/v1/orders
for i in 1 2 3 4 5 6; do curl -s -o /dev/null -w '%{http_code}\n' -u $AUTH payment-mock.external:8090/v1/orders/<id>; done
exit
kubectl scale deployment payment-mock -n external --replicas=1

# 5. Kafka from a pod: see it break, then fix it
kind load docker-image apache/kafka:4.1.2 --name kirana     # the client tools (image already on the Mac)
kubectl run kcli -n kirana --rm -it --restart=Never --image=apache/kafka:4.1.2 \
  --image-pull-policy=IfNotPresent -- /opt/kafka/bin/kafka-topics.sh --bootstrap-server kafka:9094 --list
#   Ctrl+C when it hangs. Then apply the new listener (topics are kept in the volume):
docker compose -f infra/docker-compose.yml up -d kafka
kubectl run kcli -n kirana --rm -it --restart=Never --image=apache/kafka:4.1.2 \
  --image-pull-policy=IfNotPresent -- /opt/kafka/bin/kafka-topics.sh --bootstrap-server kafka:9095 --list
```

### Predict first

1. Step 2: does `curl payment-mock:8090` (short name) work from a pod in `kirana`? Why?
2. Step 3: after the pod is replaced, does the Service's CLUSTER-IP change? Does the pod IP?
3. Step 4: out of 6 GETs for the same order, how many are 200 and how many 404?
4. Step 5: with `kafka:9094` the first connection succeeds. So why does listing topics fail?

## B4. ConfigMap and Secret

**Built:** `infra/k8s/kirana/backend-config.yaml` (ConfigMap), `infra/k8s/kirana/backend-dev-secrets.env`
(dev-only secret values), `infra/k8s/kirana/env-demo-pod.yaml` (a pod that loads both, for the experiments).
Decision (Ravi): the Secret is **created from files with `kubectl create secret`**, never written as YAML
in git. Real keys come from `backend/.env` (git-ignored); the dev defaults from the committed `.env` file.

### Before and after

| | Before (compose) | Now (cluster) |
|---|---|---|
| Settings (hosts, ports, URLs) | `environment:` in docker-compose.yml | **ConfigMap** `backend-config` |
| Passwords, keys | `env_file: ../backend/.env` | **Secret** `backend-secrets` |
| Addresses | `postgres`, `kafka:9092`, `payment-mock:8090` | `postgres`, `kafka:9095`, `payment-mock.external:8090` (B3 Services) |

The image never changes; only what is plugged into it. That is why the backend reads env vars with
`localhost` defaults (D80).

### Steps

```bash
# 1. Create both
kubectl apply -f infra/k8s/kirana/backend-config.yaml
kubectl create secret generic backend-secrets -n kirana \
  --from-env-file=backend/.env \
  --from-env-file=infra/k8s/kirana/backend-dev-secrets.env

# 2. Look at them
kubectl get configmap backend-config -n kirana -o yaml       # plain text
kubectl describe secret backend-secrets -n kirana            # sizes only, values hidden
kubectl get secret backend-secrets -n kirana -o yaml         # values... base64
kubectl get secret backend-secrets -n kirana -o jsonpath='{.data.DB_PASSWORD}' | base64 -d; echo

# 3. What a container receives
kubectl apply -f infra/k8s/kirana/env-demo-pod.yaml
kubectl exec -n kirana env-demo -- env | sort                # config AND secrets as plain env vars
kubectl exec -n kirana env-demo -- ls /config                # one file per ConfigMap key
kubectl exec -n kirana env-demo -- nc -zv postgres 5432      # the address works from a pod

# 4. Change the ConfigMap while the pod runs
kubectl patch configmap backend-config -n kirana -p '{"data":{"DB_POOL_SIZE":"20"}}'
kubectl exec -n kirana env-demo -- sh -c 'echo env=$DB_POOL_SIZE'          # right away
kubectl exec -n kirana env-demo -- cat /config/DB_POOL_SIZE                 # now, and again after ~1 min
kubectl delete pod env-demo -n kirana && kubectl apply -f infra/k8s/kirana/env-demo-pod.yaml
kubectl exec -n kirana env-demo -- sh -c 'echo env=$DB_POOL_SIZE'          # after a restart

# 5. Break it: a pod whose Secret is missing
kubectl delete secret backend-secrets -n kirana
kubectl delete pod env-demo -n kirana && kubectl apply -f infra/k8s/kirana/env-demo-pod.yaml
kubectl get pods -n kirana                                   # STATUS?
kubectl describe pod env-demo -n kirana | tail -5            # Events say why
#   fix: run the create secret command from step 1 again; the pod starts by itself

# 6. Clean up: the demo pod and the test key
kubectl delete pod env-demo -n kirana
kubectl apply -f infra/k8s/kirana/backend-config.yaml        # does this remove DB_POOL_SIZE?
kubectl get configmap backend-config -n kirana -o jsonpath='{.data.DB_POOL_SIZE}'; echo
```

### Predict first

1. Step 2: is a Secret encrypted? Can you read `DB_PASSWORD` without knowing anything?
2. Step 3: does the container see secrets encoded or as plain text?
3. Step 4: after the patch, does `$DB_POOL_SIZE` show 20 in the running pod? Does `/config/DB_POOL_SIZE`?
4. Step 5: does the pod start without its Secret? What STATUS do you expect?
5. Step 6: does `apply` with the original file remove the key you patched in?

## B5. The backend in the cluster: web + worker

**Built:**
- `infra/k8s/kirana/backend.yaml`: Deployments `backend-web` and `backend-worker` (one image), Service `backend-web`.
- Backend code: `SchedulingConfig` switches all 8 jobs off with `kirana.jobs.enabled=false`;
  `TokenService` loads the JWT key from `kirana.auth.signing-key` (generates one when unset, as before);
  `application.yml` declares both plus `spring.kafka.listener.auto-startup`. Tests: `TokenServiceTest`
  (pods sharing a key accept each other's tokens; separate keys don't; a bad key stops startup).
- `payment-mock.yaml`: webhooks now go to `http://backend-web.kirana:8080`.

Decisions (Ravi): listeners only in the worker (D81); one JWT key from a Secret (D82).

### Before and after

| Problem | Before | Now |
|---|---|---|
| 3 web pods = 3× every job (duplicate relays, double refund retries) | Jobs run in every process | `KIRANA_JOBS_ENABLED=false` on web; jobs only in the 1 worker (D79) |
| Two workers overlap during a deploy | Default rollout starts the new pod first | Worker uses `strategy: Recreate`: old stops, then new starts |
| Scaling web rebalances Kafka consumers | Listeners in every process | `KAFKA_LISTENERS_ENABLED=false` on web (D81) |
| Token from pod A → 401 on pod B | Each process generates its own key | All pods load one key from the Secret `backend-jwt` (D82) |
| HTTP reaching the worker | – | The Service selects `component: web` only |

```
                         ┌─ backend-web pod ┐   HTTP only
Service backend-web ────→├─ backend-web pod ┤   (jobs off, listeners off)
  (component=web)        └─ backend-web pod ┘
                            backend-worker pod   jobs + listeners, exactly 1, Recreate
all pods: backend-config + backend-secrets + backend-jwt  →  postgres, kafka:9095, redis, minio (B3)
```

### Steps

```bash
# 0. One copy of the backend at a time (D80): stop it on the Mac / in compose.
#    The browser's checkout page must reach the SAME payment-mock the backend uses, so stop the
#    compose copy too (its port 8090 is reused by a port-forward in step 5).
python3 infra/infra.py stop backend
docker compose -f infra/docker-compose.yml stop payment-mock

# 1. New backend image (the code changed), into the cluster
docker build -t kirana-backend:dev backend
kind load docker-image kirana-backend:dev --name kirana

# 2. The shared JWT key: made once, kept out of git (*.pem is ignored), stored in a Secret
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out infra/k8s/kirana/jwt-private.pem
kubectl create secret generic backend-jwt -n kirana \
  --from-file=KIRANA_JWT_PRIVATE_KEY=infra/k8s/kirana/jwt-private.pem

# 3. payment-mock's new webhook URL (its pod is replaced: in-memory orders are gone, fine)
kubectl apply -f infra/k8s/external/payment-mock.yaml

# 4. The backend (second terminal: kubectl get pods -n kirana -l app=backend -w)
kubectl apply -f infra/k8s/kirana/backend.yaml
kubectl logs -n kirana deploy/backend-web    | grep -E "JWT signing key|Started|partitions assigned|Outbox relay"
kubectl logs -n kirana deploy/backend-worker | grep -E "JWT signing key|Started|partitions assigned|Outbox relay"

# 5. Use the shop in the browser, the frontend still on the Mac (Vite proxies /api to localhost:8080)
kubectl port-forward -n kirana svc/backend-web 8080:8080 &
kubectl port-forward -n external svc/payment-mock 8090:8090 &
python3 infra/infra.py start frontend          # http://localhost:5173: log in, order, pay
kubectl logs -n kirana deploy/backend-worker --tail=20 | grep -E "Outbox relay|payments.v1"
```

```bash
# 6. Web at 3: does a token work on every pod?
kubectl scale deployment backend-web -n kirana --replicas=3
kubectl run tmp -n kirana --rm -it --restart=Never --image=curlimages/curl:8.11.1 -- sh
#   inside it:
T=$(curl -s -H 'Content-Type: application/json' -d '{"email":"ravi@kirana.test","password":"kirana123"}' \
    backend-web:8080/auth/login | sed 's/.*"accessToken":"\([^"]*\)".*/\1/')
for i in 1 2 3 4 5 6 7 8 9; do curl -s -o /dev/null -w '%{http_code} ' -H "Authorization: Bearer $T" backend-web:8080/orders; done; echo
exit

# 7. Break it: no shared key (the pods fall back to their own keys)
kubectl delete secret backend-jwt -n kirana
kubectl rollout restart deployment/backend-web -n kirana
kubectl rollout status deployment/backend-web -n kirana
#   repeat step 6 (new login, 9 GETs). Then fix it:
kubectl create secret generic backend-jwt -n kirana \
  --from-file=KIRANA_JWT_PRIVATE_KEY=infra/k8s/kirana/jwt-private.pem
kubectl rollout restart deployment/backend-web -n kirana

# 8. Recreate vs RollingUpdate (watch: kubectl get pods -n kirana -l app=backend -w)
kubectl rollout restart deployment/backend-worker -n kirana
kubectl rollout restart deployment/backend-web -n kirana

# 9. Back to 1 web pod
kubectl scale deployment backend-web -n kirana --replicas=1
```

Back to the Mac later: `kubectl scale deployment backend-web backend-worker -n kirana --replicas=0`,
stop the port-forwards (`kill %1 %2`), `docker compose -f infra/docker-compose.yml start payment-mock`,
`python3 infra/infra.py start backend`.

### Predict first

1. Step 4: which of the two logs has `Outbox relay` and `partitions assigned`? Which has neither?
2. Step 6: out of 9 GETs on 3 pods, how many 200s?
3. Step 7: after the key is gone, how many 200s, and what are the others?
4. Step 8: during the worker's restart, is there ever a moment with 2 worker pods? With 0? And for web?
5. Step 4/5: the Service has no readiness check yet (B6). What could a request get while a new web
   pod is still starting?

### What happened (run by Claude at Ravi's request)

- Both pods logged `JWT signing key: loaded from configuration` with the **same kid**. Only the
  worker logged `partitions assigned` (3 groups, via `kafka:9095`) and `Outbox relay`.
- Order 2 end to end through the cluster: web took the order; payment-mock (namespace `external`)
  sent its webhook to `backend-web.kirana` (200); the **worker** consumed `payments.v1` (PAID),
  relayed `OrderPaid`, consumed `orders.v1` and shipped it to `warehouse-mock.external` (`shp_...`).
- Web at 3, one token, 9 GETs: **9 × 200**, served 2 / 3 / 4 by the three pods.
- Secret deleted + web restarted: each pod `generated at startup`; **2 × 200, 7 × 401** (only the
  pod that issued the token accepts it). Secret back + restart: 9 × 200.
- Worker restart (Recreate): old pod Terminating → gone, then the new one: never 2 workers.
  Web restart (RollingUpdate): a new pod Running before each old one stops: never 0.
- Found on the way:
  - Pods were "Running" 3 s after apply, but Spring started at 11 s: without a readiness probe,
    Kubernetes can't tell started from ready, and a rollout kills old pods too early (B6).
  - Old pods end in `Error` (exit 143 on SIGTERM), not `Completed`: graceful shutdown (B8).
  - `kubectl port-forward svc/...` picks ONE pod at start and dies with it ("lost connection to
    pod"): after a rollout, restart it. Real traffic goes through the Service, not port-forward (B7).

## K1 (= B6). Probes and resources

**Built:** startup, readiness and liveness probes plus memory/CPU sizing on all four Deployments
(`infra/k8s/kirana/backend.yaml`, `infra/k8s/external/*.yaml`); probe endpoints in
`application.yml`; `infra/k8s/tests/k1.sh` (20 checks). Decision D85. Run by Claude.

### The problems

1. **Traffic before the app is up.** Kubernetes called a pod ready the moment its container
   started; Spring needs ~11 s more. Measured: web scaled 1 → 3 under load, **954 of 10,835 requests
   failed** (connection refused) in ~9 s.
2. **No way to detect a hung app.** A stuck JVM stayed in the Service forever.
3. **No resource sizing.** No requests (scheduler placed pods blind), no limits, and a hand-set
   `-Xmx384m`. Measured: the JVM uses ~250 MB **outside** the heap (RSS 575–650 MiB with a 384 MB heap).

### What was done, and how it works

| Problem | Fix | How |
|---|---|---|
| Traffic too early | **readinessProbe** on `/actuator/health/readiness` | Spring says ready only after startup; until then the pod is not in the Service's endpoints |
| Slow start mistaken for a hang | **startupProbe** (2 s × 60 = 2 min) | liveness/readiness don't start until it passes |
| Hung app | **livenessProbe** on `/actuator/health/liveness` (3 × 10 s) | fails → container restarted |
| Cascading restarts | probes check **only the app itself**, not Postgres/Kafka/Redis | a DB blip must not restart every pod |
| Sizing | memory request = limit (768 Mi web, 1 Gi worker, 128 Mi mocks); CPU request 250m, **no CPU limit**; heap = 55% of the limit | heap 424 MiB + ~250 MiB outside it fits 768 Mi |

### Results

| Test | Before | After |
|---|---|---|
| Scale web 1 → 3 under load | 954 failed | **0 failed** of 7,324 (new pods got traffic only once ready) |
| Rollout of a new web pod | "ready" in 3 s (container started) | ready in 12 s (Spring ready) |
| JVM frozen | stays in the Service | out of the Service at +15 s (readiness), restarted at +61 s (liveness 30 s + 30 s grace, since a frozen process ignores SIGTERM) |
| Memory after | – | web RSS 515 / 768 Mi, worker 531 / 1024 Mi |

Drills:
- **OOMKilled:** web limit 350 Mi → new pod `OOMKilled`, exit 137, `CrashLoopBackOff`; the **3 old pods
  kept serving** (a rolling update never removes old pods until new ones are ready). `rollout undo`.
- **CrashLoopBackOff:** worker `DB_HOST=postgress` → `logs --previous` shows
  `UnknownHostException: postgress`. With `Recreate` there was **no old worker left**: no jobs ran
  until the fix (D79's cost, and a future incident for the agent).
- Found: `kill -STOP 1` inside the container does nothing: the app is PID 1 of its namespace, and
  Linux ignores SIGSTOP/SIGKILL sent to it from inside. Frozen from the node (`crictl inspect` → host
  PID) instead.

### Interview questions

1. Your readiness probe checks the database. The database has a 20-second hiccup. What happens to
   your service, and how would you design the probes instead?
2. A pod's memory limit is 1 GiB and `-Xmx` is 1 GiB. Why does it get OOMKilled, and how do you
   size the heap?

## K2 (= B7). Everything in the cluster behind a Gateway

**Built:** Envoy Gateway 1.10 (Helm) + `infra/k8s/kirana/gateway.yaml` (GatewayClass, EnvoyProxy,
Gateway, three HTTPRoutes); `frontend.yaml` (nginx, 2 replicas); `kirana-ai.yaml` (ai-api, ai-worker,
ai-catalog, `ai-setup` Job) + `kirana-ai-dev-secrets.env`; fixed ports in `kind-config.yaml`;
payment-mock as NodePort 30090; `infra/k8s/up.sh` (whole cluster from nothing, ~5 min);
`infra/k8s/tests/k2.sh` (9 checks). Decision D86. Run by Claude.

### The picture

```
Mac                      kind node (control-plane)            pods
localhost:80   ──────►  NodePort 30080 ──► Envoy ──┬─ /     → frontend:80      (nginx, files)
                                                   ├─ /api  → backend-web:8080 (/api stripped)
                                                   └─ /ai   → ai-api:8000      (/ai stripped, 300 s)
localhost:8090 ──────►  NodePort 30090 ──────────────────── → payment-mock:8090 (checkout page)
```

### Run it

```bash
infra/k8s/up.sh --reset          # recreate the cluster and deploy everything (needs images built)
bash infra/k8s/tests/k2.sh       # 9 checks, ~1.5 min
open http://localhost            # the shop: log in, order, pay, chat. No Vite, no port-forwards.
```

New Qdrant volume (chat says "collection 'kirana_kb' does not exist"): seed the KB once:

```bash
kubectl run ai-seed-kb -n kirana --rm -i --restart=Never --image=kirana-ai:dev \
  --overrides='{"spec":{"containers":[{"name":"s","image":"kirana-ai:dev","imagePullPolicy":"IfNotPresent",
  "command":["python","-m","kirana_ai.cli","seed-kb"],"envFrom":[{"configMapRef":{"name":"kirana-ai-config"}},
  {"secretRef":{"name":"kirana-ai-secrets"}}]}]}}'
```

### Results

| Test | Result |
|---|---|
| Routing `/`, `/api/products`, `/ai/health` | 200 / 200 / 200 (`/` served by nginx; SPA paths like `/orders` too) |
| Full flow | login → cart → order → checkout on :8090 → verify → PAID with a shipment id |
| AI chat | 11 token events over 1.5 s; first token at **22 s** (Envoy's default 15 s timeout would have cut it) |
| No port-forwards | none running |
| Restart backend-web under load | 0 failed of 74 requests; shop works after |

### Found on the way

- **The port-forward died silently** (pod healthy, 2.5 days, 0 restarts): Vite's `/api` got
  connection refused → 500 on login. Pod status said nothing was wrong.
- **Docker Desktop restarted** (memory raised to 11.5 GB): kind nodes came back (restart policy),
  compose infra did not (none set) → backend CrashLoopBackOff, `Connection to postgres:5432 refused`.
  Node IPs were reassigned, and cloud-provider-kind's load balancer kept sending to the old ones.
- **cloud-provider-kind on macOS** publishes on a random host port that changes on every restart
  (60755 → 60984 → 49310). Replaced by fixed `extraPortMappings` (D86).
- Envoy Gateway's NodePort default is `externalTrafficPolicy: Local`: only nodes running an Envoy
  pod answer, and localhost:80 enters through the control-plane node. Set to `Cluster`.
- The KB had never been seeded into this Qdrant volume (same gap as A4).

### Interview questions

1. Your chat endpoint streams over SSE through nginx and an L7 load balancer. Users see the whole
   answer arrive at once, or cut off after 15 s. Where do you look, and what do you change?
2. Ingress vs Gateway API: why split GatewayClass / Gateway / HTTPRoute into three objects, and who
   owns each in a company with a platform team?

## K3 (= B8). CI, deploy by SHA, rollouts

**Built:** `.github/workflows/backend.yml` (test → multi-arch image `ghcr.io/ravikant06/kirana-backend:<sha>`);
`infra/k8s/deploy.sh [<sha>|undo]`; SIGTERM → clean exit 0 (`KiranaApplication`); Dockerfile builds
Maven on the builder's platform; `infra/k8s/tests/k3.sh` (9 checks) + `rollout_load.py`. Decision D87.
Run by Claude.

### The flow

```
git push ──► Actions: mvn verify (Testcontainers) ──green──► build amd64+arm64 ──► GHCR :<sha>
                                   └─red──► no image (the bad-deploy commit stopped here)
infra/k8s/deploy.sh <sha> ──► patch image + change-cause ──► rolling update ──► rollout history
infra/k8s/deploy.sh undo  ──► previous revision, cause "rollback from <sha>"
```

### Results

| Test | Result |
|---|---|
| CI | test 131 s, image 68 s (cached); the bug commit failed `Stage2IntegrationTest` → no image |
| Deploy by SHA | pods run `:<sha>`; `rollout history` shows `deploy <sha>: <commit subject> (who, when)` |
| Rollout under load (2 web pods, 10 clients) | **0 failed of 73,393**; old pods end **Completed, exit 0** (before: `Error`, 143) |
| Bad deploy + undo | misspelled sort property, built with tests skipped: pods Running and Ready, every product page **500** (`PropertyReferenceException: createAt`); `deploy.sh undo`: 200 again in **20 s** |
| Flyway, old + new pods | additive V11 applied by the first new pod while old ones served: **0 failed of 152,864**; rollback to V10 code also works (`Schema has a version (11) newer than ... (10)`: a warning) |

### Found on the way

- **Zero failures even before**: Boot 4 already shuts down gracefully (readiness off, in-flight
  requests finish). The real problem was only the exit code: every normal deploy looked like a crash.
- **First CI image was amd64 only** → `ImagePullBackOff`, "no match for platform in manifest". Users
  saw nothing (web's old pods stayed), but the worker (`Recreate`) was down until `rollout undo`.
  deploy.sh now refuses an image without the nodes' CPU.
- **Change cause trap**: annotating before `set image` stamped the new cause on the previous revision
  too; `rollout undo` kept the bad deploy's cause on the rollback. Both fixed in deploy.sh.
- The ready-but-wrong deploy is invisible to probes: only error rate shows it (K7 metrics, K9 alert).
- My own slip: named the drill migration V10, which already existed (`V10__auth.sql`); CI failed
  with "Found more than one migration with version 10" before anything reached the cluster.

### Run it

```bash
infra/k8s/deploy.sh               # deploy the last backend commit's CI image
bash infra/k8s/tests/k3.sh        # 9 checks, ~3 min
infra/k8s/deploy.sh undo          # roll back one revision
kubectl rollout history deploy/backend-web -n kirana
```

### Interview questions

1. A deploy goes out, all pods are Running and Ready, and checkout error rate jumps to 30%. Walk
   through how you find that it was the deploy, which commit, and how you get back.
2. You need to rename a column used by the running code, with zero downtime and the option to roll
   back at every step. Which releases and migrations do you ship, in what order?
