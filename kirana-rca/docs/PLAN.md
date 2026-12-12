# Kirana RCA Agent: build plan

The problem is in [PROBLEM.md](PROBLEM.md). This file separates what Ravi has **decided** from what
is still **open**; open items are decided when their phase starts. Only the current phase is planned
in detail.

**Goal:** a production-grade agent and RAG system on LangChain and LangGraph (evals, guardrails,
memory, persistence, observability, testing, CI, deployment), built on the local kind cluster in a
shape that maps one to one to GKE. It must hold up in senior AI engineer interviews. Code stays
simple and commented; the production quality comes from the practices, not from clever code.

## Decided

| # | Decision |
|---|---|
| 1 | Two servers sharing one tools package: an **agent server** and an **MCP server**. The package knows nothing about MCP or LangGraph; both servers are thin wrappers around it. |
| 2 | The agent calls its tools in-process (no MCP between the agent and its tools). |
| 3 | The MCP server first offers only the direct tools; `investigate` (start / get) comes after the agent is evaluated. |
| 4 | A person starts every investigation; no alert webhook (D93). Firing alerts are evidence. |
| 5 | **The agent is built first, started from a CLI.** Slack and authentication come in a separate, later phase. |
| 6 | Kubernetes access from the CLI: the CLI user's kubeconfig, **impersonating a read-only identity** (`--as=system:serviceaccount:rca:rca-reader`), so the agent can't change anything even when the user is an admin. |
| 7 | Local only: kind, Prometheus, Grafana, Loki, Tempo, OpenTelemetry. Production mapping (explained, not deployed): GKE with Managed Prometheus, Cloud Logging, Tempo or Cloud Trace. Each signal sits behind an interface with a local adapter, so the mapping is one adapter per signal. |
| 8 | LangGraph for the agent loop. |
| 9 | Lessons from a first internal version (a hand-written loop, reviewed 2026-12-12; ideas only, no code): a `resolve_reference` tool, code tools, the Slack-style thread key as `thread_id` from day one, a compact platform context in the prompt, no shell or pod-exec tools ever, approval enforced on the server. |
| 10 | Task-level tools plus one general fallback (`get_resource`). |
| 11 | The model is configuration, not code: LangChain's `init_chat_model(RCA_MODEL)`. |
| 12 | First model: Gemini (`google_genai:gemini-3.5-flash`, as kirana-ai); Claude compared in R2. |
| 13 | The code lives in its own folder, `kirana-rca/`, in this repo (next to the lab, catalog and runbooks it uses), with its own CI workflow and image. |
| 14 | Agent tracing in three layers: **Postgres is the system of record** (LangGraph checkpointer + investigations table + a `trace_steps` table written by a LangChain callback: every LLM and tool call with timing, tokens, cost; also the audit record); **OpenTelemetry spans to Tempo** (links the agent to Kirana's traces); **LangSmith** (hosted, free tier) as the viewer for debugging, comparing runs and evals. Kirana's data is synthetic, so sending it to LangSmith is fine; with real production data the viewer would be self-hosted (Langfuse or Phoenix). |

## Open (decided when the phase starts)

| Item | Options | Leaning |
|---|---|---|
| Investigation queue (R5) | Postgres table with `SKIP LOCKED`, Kafka, Redis | Postgres |
| Vector store (R4) | Qdrant (running), pgvector | decide in R4 |

## Production standard (every phase meets it)

| Area | What "done" includes |
|---|---|
| Code quality | `uv` + lockfile, ruff, type checks (mypy), pre-commit; CI runs lint, types, tests on every push |
| Code style | simple code; a short comment on each logical step; every function's docstring says what it does, its input and its output, in short, simple language; enough logs (start / end of each node and tool, decisions and why, counts, durations, errors, with ids as fields; never secrets or full payloads) |
| Configuration | typed settings from the environment (pydantic-settings); no address or secret in code |
| Testing | unit tests with fake sources; graph tests with a fake LLM (deterministic); adapter tests against kind; a test that `tools/` imports no LangChain or MCP |
| Evals | offline eval suite over the incident lab; **recorded tool outputs** so the suite also runs in CI without the cluster; a score gate on prompt or model changes |
| Grounding | every claim in the report cites the tool call it came from; a check rejects claims without evidence |
| Guardrails | tool output marked as untrusted data in the prompt, secret redaction, input limits, structured output validated, budgets (steps, tokens, time, cost) |
| Reliability | timeouts and retries with backoff on LLM and tool calls; model fallback; an investigation resumes after a crash (checkpointer); cancellation |
| Persistence | Postgres: LangGraph checkpointer (short-term memory), store (long-term memory), investigations table (status, report, tokens, cost, prompt version); Alembic migrations |
| Observability | OpenTelemetry spans per node, tool call and LLM call (GenAI conventions) into the existing Tempo; Prometheus metrics (investigations, duration, tokens, cost, tool errors); JSON logs to Loki; every step in Postgres (`trace_steps`); LangSmith for viewing runs (decision 14) |
| Prompts | prompts in versioned files; the version recorded on every investigation and trace |
| Security | read-only identity, no shell or exec tools, audit log of every tool call, approval enforced on the server |
| Deployment | Docker image (one image, several commands); Kubernetes manifests in namespace `rca` with probes, limits, RBAC; GKE mapping documented |
| Docs | architecture, ADRs for decisions, a runbook for the agent itself, its own SLOs (latency, success rate) |

## Phases

Each phase gets its own plan, `docs/phases/R<n>.md` (goal, done-when, what gets built, decisions,
tests, how to run it), written and confirmed by Ravi before any code.

| Phase | Build | Learn | Done when |
|---|---|---|---|
| **R0. Foundations** | project skeleton (layout below), uv, lint, types, pre-commit, CI workflow, settings, JSON logging, OpenTelemetry setup, Dockerfile, `rca` namespace + read-only RBAC, Postgres schema `rca` | production Python project setup | CI green on a small but real skeleton; the image runs in kind |
| **R1. Tools + agent + CLI** | tools package with local adapters; LangGraph agent with a structured, cited report; parallel tool calls, context management, verifier (rule checks), prompt and tool-result caching; budgets; Postgres checkpointer; investigation service; CLI; tracing (trace_steps callback, OTel, LangSmith) | tool design, graphs, state, routing, tool calling, structured output, streaming, short-term memory | the agent finds the root cause of 3 lab incidents from the CLI, with cited evidence; graph tests pass with a fake LLM |
| R2. Evals | eval runner over the 15 incidents, live and from recorded outputs (CI); scorers: rules from the answer keys + LLM-as-judge with a rubric, the judge checked against hand grades; cost and time per run; model comparison; feedback command; measure the verifier and caching | datasets, judges, regressions, eval-driven development | a score per model; CI fails when a change lowers it |
| R3. MCP server | the same tools for Claude Code (streamable HTTP); runbooks as resources; an "investigate" prompt | MCP tools, resources, prompts, transports | Claude Code investigates an incident with them |
| R4. RAG | ingestion pipeline (incremental, idempotent, versioned documents) for runbooks, architecture docs, past reports; chunking, embeddings, hybrid search, reranking, metadata filters, citations; retrieval evals (recall@k, MRR) on labelled questions | production RAG | retrieval metrics reported; R2's score shows whether RAG helps |
| R5. Long-term memory, approvals, API | past investigations summarised into memory; HTTP API (start / get / stream / cancel) with a worker; proposed fixes stored, approved by a person, run once, audited | long-term memory, human-in-the-loop, web/worker split | an approved rollback, audited; an investigation survives an API restart |
| **R6. Slack + authentication** | Slack app; the authentication below | integration, identity, service-to-service auth | see below |
| R7. Hardening | prompt-injection test set, model fallback drills, caching, rate limits per user, load test of concurrent investigations, the agent's own alerts and runbook | production operations | an injected log line doesn't change the outcome; the agent meets its SLOs under load |

### R1 tools

| Tool | Answers |
|---|---|
| `list_alerts` | what is firing, since when, which runbook |
| `get_service` | from the catalog: dependencies, behaviour when each is down, where its signals are |
| `query_metrics` | PromQL over a time range, summarized |
| `search_logs` | log lines by service, level, text, time; grouped by message |
| `search_traces`, `get_trace` | slow or failed requests; one trace as a tree |
| `get_workloads` | pods and deployments: replicas, restarts, last exit reason, limits, rollout state |
| `get_events` | what Kubernetes did (from Loki, kept 7 days) |
| `get_changes` | rollouts with change-cause and image SHA, changed ConfigMaps / Secrets (names, times), new Jobs |
| `get_commit` | the diff behind an image SHA |
| `get_runbook` | one runbook by alert name |
| `resolve_reference` | an order id, trace id or URL → which service, time window and signals to look at |
| `search_code`, `read_file` | find and read source code at the commit that is deployed |
| `get_resource` | fallback: one Kubernetes object of an allowlisted kind (Ingress, Service, HPA, PVC, Node, NetworkPolicy, Job, CronJob, StatefulSet, ConfigMap), cleaned, Secret values never returned, redacted, size-capped |

Tools answer an on-call engineer's questions rather than wrapping raw APIs: fewer calls, fewer tokens,
one place for output limits and redaction; `get_resource` is the one general fallback. R2 can compare
this against fine-grained tools (accuracy, tool calls, cost).

R1 agent details:
- **Thread key** from day one: `<source>:<conversation>` (`cli:<uuid>` now, `slack:<channel>:<thread_ts>` in R6).
- **Platform context** in the system prompt, generated from `docs/service-catalog.yaml`. RAG takes over in R4.
- **Large outputs** are reduced inside the tools (logs grouped by message, metrics summarized), not cut to the first lines.
- **Investigation service:** one entry point (start, get, cancel) used by the CLI now and by the API,
  MCP and Slack later; every investigation is a row with status, report, tokens, cost, prompt version.
- The graph's state and nodes are designed with Ravi at the start of R1, before code.

## AI engineering features: build or reject

Each one judged against what this agent needs, not added for the list (decided with Ravi 2026-12-12).

| Group | Feature | Why | Phase |
|---|---|---|---|
| **Build** | Parallel tool calls | an on-call engineer checks logs, metrics and pods at once; the model supports it; less time per step | R1 |
| **Build** | Context management | logs are large: 15 tool calls fill the context, raise cost, and the model loses the middle. Reduced inside the tools (group, summarise), plus trimming old steps | R1 |
| **Build** | Verifier (critic node) | the worst RCA failure is a confident wrong cause. Rule checks first (every claim cited, citations real); an LLM check kept only if R2 shows it helps for its cost | R1, measured in R2 |
| **Build** | Provider prompt caching | the same system prompt and tool list are sent on every loop step | R1, measured in R2 |
| **Build** | Tool-result cache per investigation | models repeat calls; a cache fixes looping properly instead of a prompt rule | R1 |
| **Build** | Feedback | `rca feedback <id> up/down "comment"`: stored in Postgres and sent to LangSmith; runs marked down become candidate eval cases. Slack buttons in R6 | R2, R6 |
| **Reject** | Multi-agent sub-investigations | our incidents have one cause and hypotheses depend on each other; one agent with ~15 tool calls handles it; sub-agents re-read context (cost, coordination). Would be justified with many independent expensive checks, several clusters, or investigations longer than one context | — |
| **Reject** | Model routing (cheap model for summaries, strong for reasoning) | pays off at high volume; ours is a few investigations a day, too few for the saving to matter. The answer if asked: the model is per-node configuration, so routing is a setting once volume justifies it | — |
| **Reject** | Semantic cache | RCA answers depend on live state: yesterday's answer to "why is checkout failing?" is wrong today | — |
| **Reject** | Prompt canary / A-B rollout | one user, nothing to split; the R2 eval gate does the job before release | — |
| **Out of scope** | Fine-tuning | the knowledge changes daily (incidents, deploys, runbooks): RAG and memory, not weights | — |

## Code layout

```
kirana-rca/
├── pyproject.toml, uv.lock     dependencies, tool settings (ruff, mypy, pytest)
├── Dockerfile                  one image; commands: cli, api, worker, mcp
├── Makefile                    lint, test, eval, image, deploy
├── migrations/                 Alembic: schema rca (investigations, checkpoints, store)
├── deploy/k8s/                 namespace rca, read-only RBAC, Deployments, ConfigMap, Secret refs
├── docs/                       PROBLEM, PLAN, architecture, adr/, the agent's runbook
├── src/kirana_rca/
│   ├── core/                   settings, logging, telemetry (OTel), errors
│   ├── tools/                  SHARED: no LangChain / LangGraph / MCP imports
│   │   ├── registry.py         tools: name, description, typed input and output
│   │   ├── context.py          ToolContext: sources, time window, limits
│   │   ├── redact.py           secret redaction for every output
│   │   ├── sources/            interfaces (base.py) + local adapters: loki, prometheus, tempo, kubernetes, git
│   │   └── alerts.py logs.py metrics.py traces.py workloads.py resources.py events.py
│   │       changes.py code.py catalog.py runbooks.py reference.py
│   ├── agent/                  LangGraph: llm.py, tools.py (LangChain wrappers), state.py, graph.py,
│   │                           nodes/, prompts/ (versioned files), guardrails.py, report.py (cited report)
│   ├── rag/                    (R4) ingest/, retrieve/, evaluate/
│   ├── memory/                 (R5) long-term memory on the LangGraph store
│   ├── persistence/            investigations repository, checkpointer and store setup
│   ├── service/                investigation service: start, get, cancel, stream (the one entry point)
│   ├── interfaces/             cli.py, api/ (R5), mcp/ (R3), slack/ (R6)
│   └── worker.py               (R5) runs queued investigations
├── evals/
│   ├── datasets/               incidents (from the lab's answer keys) + recorded tool outputs
│   ├── scorers/                rule scorers, LLM judge, rubric
│   └── run.py                  live run against the lab, or replay from recordings
└── tests/                      unit/ (fake sources), graph/ (fake LLM), integration/ (kind)
```

Dependencies point one way: `interfaces → service → agent → tools → sources`. Swapping Loki for Cloud
Logging is one new file in `tools/sources/`.

## Rules (all phases)

- **No shell tool and no exec into pods, ever.** A "safe command" allowlist doesn't stop `curl` to the
  cloud metadata server, which returns the service's own credentials; with logs flowing into the LLM
  (prompt injection) that is a credential leak.
- **Read-only by default.** Every tool reads; changes are separate actions (R5).
- **Approval is enforced on the server** (R5): the agent stores a proposed action with an id; a person
  (not the requester's session, not an LLM) approves that id; it runs once, with the identity and the
  decision in the audit log. An endpoint that runs any action it is given is not approval.
- **Secret redaction in the tools package**, for every tool's output, before anything reaches an LLM.
- **Tool output is untrusted data**, never instructions.

## Parked: authentication (decide in R6)

```
 Slack ────────(1)────────► rca-agent ──(5)──► evidence (cluster, Loki, Prometheus, Tempo, Git)
 CLI ──────────(2)────────►     ▲     ──(6)──► LLM
 Claude Code ─(3)─► rca-mcp ─(4)┘  (only for investigate)
                       └───(5)──► evidence (direct tools)
```

| # | Connection | Local options | Cloud Run + GKE options |
|---|---|---|---|
| 1 | Slack → agent | Socket Mode (outbound connection, app token, no public URL) | HTTP events to a public URL, Slack signature checked on every request |
| 2 | CLI → agent | in-process (R1); or the agent's API with a token | Google identity token, checked by Cloud Run |
| 3 | Claude Code → rca-mcp | shared token in a header; Kirana JWTs with an `rca:investigate` permission (per person, expire) | OAuth with Google sign-in; Cloud Run login via `gcloud run services proxy` |
| 4 | rca-mcp → agent | service token | Cloud Run IAM (rca-mcp's service account may invoke rca-agent; short-lived Google token) |
| 5 | servers → evidence | CLI user's kubeconfig impersonating `rca-reader` (decided); in-cluster read-only ServiceAccount | each service account's viewer roles (GKE, Logging, Monitoring, Trace) |
| 6 | agent → LLM | API key from a Secret / `.env` | Secret Manager, or Vertex AI with the service account (no key) |

Rules for whichever options are chosen:
- Never forward a person's token to another service (MCP forbids token passthrough). A trusted service
  passes the person's **identity** (`user=...`) instead.
- Connection 4 must say both which service calls (rca-mcp) and which person asked: needed for audit,
  per-person limits and, in R5, approvals that only a person may give.
- Slack: check the Slack user id against an allowlist before any approval can be given.
