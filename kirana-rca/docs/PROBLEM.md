# Kirana RCA Agent: problem definition

Phase 2 of the project (D83). Nothing here is built until Phase 1 (Kirana + Stage 14
Observability, milestones K1–K10 in `CLAUDE.md`) is done; the build plan (`PLAN.md`) is written
then, from this document.

## 1. The problem

When production breaks, the on-call engineer spends the first one to two hours **gathering
evidence**, not fixing: which service is failing, what changed (deploy, config, dependency),
logs from several places, Kubernetes events, recent commits and CI runs, the runbook, whether it
happened before. It is slow, depends on who is on call, and the knowledge leaves with people.

**Goal:** given a question from a person (Slack, CLI, or Claude Code over MCP), for example
"checkout is failing, why?", the agent investigates the way a senior on-call engineer would and
returns a root-cause report **with evidence for every claim**, in minutes, and **never changes
anything without human approval**. A person starts every investigation; the alerts that are
firing are the agent's first piece of evidence, not its trigger (D93).

**Non-goals:** auto-remediation; replacing monitoring; a chatbot over logs.

## 2. Capabilities

| # | Capability | What it does |
|---|---|---|
| 1 | Triggers | a person asks: Slack mention, CLI, MCP (Claude Code). One core, several transports. No alert webhook (D93); it would be one more transport. |
| 1b | Alert state as evidence | first step of triage: what is firing now and since when (Prometheus `ALERTS`, K9 rules). Each alert carries its severity, its service in the catalog and its runbook. The rules define "broken" in numbers, so the agent doesn't guess what normal is |
| 2 | Hypothesis-driven investigation | triage → hypotheses → test each with tools → rank. Not "all logs into the LLM". |
| 3 | Change correlation | what changed before the alert: rollout history, image SHA → commit → diff, ConfigMap changes, CI runs |
| 4 | Dependency awareness | service catalog (`docs/service-catalog.yaml`, K9): each service's dependencies, what happens when each is down, and where its logs, metrics and traces are. "We are broken" vs "a dependency is broken", blast radius |
| 5 | Evidence-grounded output | every claim cites a log line, event, metric, commit or doc chunk; confidence per hypothesis; "unknown" is allowed |
| 6 | RAG knowledge base | runbooks (`docs/runbooks/`, one per alert, K9), release notes, architecture docs, past postmortems; hybrid search (dense + BM25). A firing alert's runbook is fetched by name, not searched |
| 7 | Human-in-the-loop actions | proposes `rollout undo`, scale, dead-letter redrive; acts only after approval (LangGraph interrupt, Slack button) |
| 8 | Learning loop | an approved RCA becomes a postmortem and goes back into the knowledge base |
| 9 | Evaluation harness | inject a known fault → run the agent → grade against ground truth; accuracy, time, cost, tool calls per run |
| 10 | Security | read-only Kubernetes RBAC, secret redaction before the LLM, tool output (logs!) treated as untrusted data (prompt injection), audit log of every tool call |
| 11 | Agent observability | traces of every step, tokens and cost per investigation, budgets (max steps, tokens, time) |

## 3. Architecture

```
            Slack / CLI / Claude Code (MCP)   (a person asks)
                               │
                ┌──────────────▼──────────────┐
                │ RCA agent (LangGraph)       │   central brain; prod: Cloud Run
                │ FastAPI, streaming, budgets │
                │ RAG knowledge base → Qdrant │
                └──────────────┬──────────────┘
                               │ MCP, authenticated
                ┌──────────────▼──────────────┐
                │ Tools MCP server            │   next to the data: one per cluster,
                │ read-only ServiceAccount    │   inside it
                └──┬────────┬────────┬──────┬─┘
        Loki  Prometheus (+ alerts)  Tempo  K8s API  GitHub (code, commits, CI)
```

Tools live where the data is, with least privilege; the brain can run anywhere. In production:
one tools server per cluster, one central agent. On kind both run in the cluster; the agent can
move to Cloud Run unchanged.

## 4. kind → production

| On kind | In production |
|---|---|
| kind cluster | GKE / EKS |
| Alloy + Loki | Loki / Cloud Logging / Datadog |
| Prometheus | Managed Prometheus |
| Tempo | Cloud Trace / Tempo |
| Prometheus alert rules, state read by the agent | the same rules (Managed Prometheus / Alertmanager); a PagerDuty incident would be one more trigger |
| service catalog YAML in git | Backstage / OpsLevel catalog |
| read-only ServiceAccount | the same, or Workload Identity |
| GitHub + Actions | the same |
| Slack app (Socket Mode) | Slack app (HTTP events) |
| runbooks in git | Confluence (one ingestion adapter) |
| Qdrant in compose | Qdrant Cloud |
| agent pod | Cloud Run (same container) |

## 5. Incidents (the eval set; built in K10: `infra/k8s/incidents/`)

15 incidents, each with an answer key (question, root cause, evidence with checks, wrong answers,
fix). The agent must not read the lab or its docs while being evaluated (lab README).

| Incident | Injected by | Expected root cause |
|---|---|---|
| payment-outage | payment-mock mode `down` | dependency down; checkout degrades (201, unpaid), breaker open, no 5xx |
| warehouse-down | warehouse-mock at 0 | downstream dependency; one consumer group retrying, lag growing |
| db-down | Postgres stopped | the shared dependency, not the app |
| qdrant-down | Qdrant stopped | AI-only blast radius; the shop is fine |
| redis-slow | a Job looping a slow Lua script on Redis | noisy neighbour: the new Job, not the network or a deploy |
| db-high-cpu | a report Job saturating Postgres' 2 CPUs | noisy neighbour: its statements top pg_stat_statements |
| worker-at-zero | backend-worker scaled to 0 | outbox not relayed (D79); nothing logs an error |
| bad-deploy | a buggy commit (branch, tests skipped) deployed by SHA | that commit; propose `rollout undo` |
| ai-broken-package | kirana-ai image without a package its code imports | that deploy; rollout stuck, old pods still serve |
| bad-config-crashloop | ConfigMap DB_HOST → a host that doesn't exist | the config change, not "the DB is down" |
| gemini-bad-key | Secret: Gemini key rotated to a wrong value | the key, not "Gemini is down" |
| jwt-secret-missing | JWT key Secret deleted, backend restarted | each pod signs with its own key: random 401s |
| oom-crash | memory limit 768→450Mi, heap 55→75% | the limit change, not a leak or the code |
| latent-bug | an import Job adds "Desi Cow Ghee (1.5 kg)" | an old parsing bug set off by new data; nothing deployed |
| poison-message | invalid JSON on orders.v1 from the Kafka CLI | parked by design; don't re-drive; find the producer |

## 6. Scale: the right dimensions

An internal tool is not judged on requests per second. Its hard dimensions, and how they are shown:

| Dimension | Shown by |
|---|---|
| Log volume per investigation | filtering pushed down to Loki/Prometheus; tokens per investigation reported |
| Many alerts at once | one cause fires several alerts (payment down: CircuitBreakerOpen + CheckoutFailing); the catalog groups them under the shared dependency instead of one hypothesis each |
| Cost and latency | budgets, caching, parallel tool calls; cost and time per RCA reported |
| Accuracy | eval harness over the incident lab |
| Many clusters | one tools server per cluster, one central agent (designed for N, run on 1) |
| Concurrent users | investigation queue + worker (the web/worker split of D79) |

Say "designed for N, tested on one cluster with injected load". Never claim scale that wasn't run.
