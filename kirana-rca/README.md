# kirana-rca

A root-cause analysis agent for the Kirana platform: a person asks ("orders aren't shipping, why?"),
the agent investigates logs, metrics, traces, Kubernetes state and recent changes, and answers with a
report in which every claim cites its evidence. LangGraph + LangChain, an MCP server for Claude Code,
evaluated against the incident lab in `infra/k8s/incidents/`.

- Problem: [docs/PROBLEM.md](docs/PROBLEM.md) · Plan and decisions: [docs/PLAN.md](docs/PLAN.md) ·
  Phase plans: [docs/phases/](docs/phases/)
- Status: **R0 (foundations)**: settings, logging, tracing, database, read-only Kubernetes access,
  image, CI. No agent logic yet.

## Setup (once)

Needs the kind cluster and compose infrastructure from `infra/k8s/up.sh`.

```bash
brew install uv
docker exec -i kirana-postgres-1 psql -U kirana -d kirana < ../infra/seed/rca-schema.sql
kubectl apply -f deploy/k8s/namespace.yaml -f deploy/k8s/rbac.yaml
cp .env.example .env          # local settings; never committed
make setup                    # dependencies + git hooks
make migrate                  # tables in schema rca
```

## Everyday

```bash
make check              # rca check from the Mac
make ci                 # lint, types, unit tests (what CI runs)
make test-integration   # against the cluster: read-only access, every dependency
make deploy-check       # build the image, run `rca check` as a pod in kind
```

`rca check` must print `ok` on every line:

```
settings     ok   env=local  model=google_genai:gemini-3.5-flash  kube=kind-kirana  as=system:serviceaccount:rca:rca-reader
prometheus   ok   ready
loki         ok   ready
tempo        ok   ready
postgres     ok   schema rca, migration 0001
kubernetes   ok   read pods: allowed · create pods: denied · read secrets: denied · pods/exec: denied
telemetry    ok   span visible in Tempo (trace …)
```

## How it is put together

```
src/kirana_rca/
  core/         settings (environment only), JSON logs (ECS), OpenTelemetry
  interfaces/   cli (rca); later api, mcp, slack
  service/      the investigation service: the one entry point          (R1)
  agent/        LangGraph graph, LangChain models and tool wrappers     (R1)
  tools/        read-only evidence tools; no LangChain / MCP imports    (R1)
  persistence/  investigations, checkpointer, store (schema rca)        (R1)
  rag/ memory/                                                         (R4, R5)
migrations/     Alembic (schema rca)
deploy/k8s/     namespace rca, read-only RBAC, config, the check Job
```

Dependencies point one way: `interfaces → service → agent → tools → sources`
(`tests/unit/test_import_rules.py` enforces the tools rule).

**Identity.** The agent can only read: a ServiceAccount (`rca-reader`) with get/list/watch on what an
on-call engineer looks at, no Secrets, no writes, no exec, no pod logs (logs come from Loki). Pods use
it directly; the CLI on the Mac impersonates it, so an admin's kubeconfig still runs read-only.
`rca check` and the integration tests prove it rather than assume it.

**Database.** Role `kirana_rca` owns schema `rca` and has no rights on the shop's tables.
