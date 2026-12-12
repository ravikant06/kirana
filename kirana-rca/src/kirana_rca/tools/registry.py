"""The registry: every tool, in one list.

The agent (LangChain tool wrappers, R1.2) and the MCP server (R3) both read this list, so a tool
is defined once and offered everywhere. A description says what the tool ANSWERS, for the model.
"""

from kirana_rca.tools import alerts, cluster, code, logs, metrics, reference, traces
from kirana_rca.tools.runner import ToolSpec

TOOLS: list[ToolSpec] = [
    ToolSpec(
        "list_alerts",
        "What is alerting right now: each firing or pending alert with severity, service, since when, summary and runbook. Usually the first thing to check.",
        alerts.ListAlertsInput,
        alerts.list_alerts,
    ),
    ToolSpec(
        "get_service",
        "A service from the service catalog: what it is, what it depends on and what happens when each dependency is down, who depends on it, its Kafka topics, where its logs/metrics/traces are, its alerts.",
        alerts.GetServiceInput,
        alerts.get_service,
    ),
    ToolSpec(
        "get_runbook",
        "The team's runbook for an alert: what it means, what to check in order, likely causes and fixes.",
        alerts.GetRunbookInput,
        alerts.get_runbook,
    ),
    ToolSpec(
        "query_metrics",
        "Run a PromQL query over the time window; each series is summarized (first, last, min, max, trend, optionally when it first crossed a threshold).",
        metrics.QueryMetricsInput,
        metrics.query_metrics,
    ),
    ToolSpec(
        "search_logs",
        "Search logs (by service, minimum level, text) and get them grouped by message with counts, first/last seen, pods and an example (incl. exception type and where it was thrown).",
        logs.SearchLogsInput,
        logs.search_logs,
    ),
    ToolSpec(
        "get_events",
        "What Kubernetes did: scaling, kills, restarts and back-offs, failed probes, scheduling. Kept 7 days. Filter by object name, reason, warnings.",
        logs.GetEventsInput,
        logs.get_events,
    ),
    ToolSpec(
        "search_traces",
        "Find requests (traces): by service, errors only, slower than N ms, or by span name. Returns trace ids to open with get_trace.",
        traces.SearchTracesInput,
        traces.search_traces,
    ),
    ToolSpec(
        "get_trace",
        "One request as a tree of spans: where the time went (each span's start and duration), which calls failed, the slowest span.",
        traces.GetTraceInput,
        traces.get_trace,
    ),
    ToolSpec(
        "get_workloads",
        "Kubernetes state of a service: deployment wanted/ready, rollout state, image, change-cause, limits; pods with restarts, last exit reason (e.g. OOMKilled) and what they wait on (e.g. CrashLoopBackOff). Without a service: an overview of all deployments, unhealthy first.",
        cluster.GetWorkloadsInput,
        cluster.get_workloads,
    ),
    ToolSpec(
        "get_changes",
        "What changed in the time window: rollouts (revision, image, change-cause), scaling, ConfigMap edits, new Jobs. A recent change is the first suspect.",
        cluster.GetChangesInput,
        cluster.get_changes,
    ),
    ToolSpec(
        "get_resource",
        "Fallback: one Kubernetes object (Ingress, Service, HPA, PVC, Node, Job, CronJob, ConfigMap, ...) when the other tools don't cover it. Secrets are not readable.",
        cluster.GetResourceInput,
        cluster.get_resource,
    ),
    ToolSpec(
        "get_commit",
        "The commit behind a deploy (a SHA, or an image ending in :<sha>): message, author, date, changed files with diffs.",
        code.GetCommitInput,
        code.get_commit,
    ),
    ToolSpec(
        "get_ci_runs",
        "How a commit was built: its CI runs, how they were triggered, their result, and each job's result (e.g. tests skipped).",
        code.GetCiRunsInput,
        code.get_ci_runs,
    ),
    ToolSpec(
        "search_code",
        "Find where a class, file or text is in the code (e.g. a class name from a stack trace).",
        code.SearchCodeInput,
        code.search_code,
    ),
    ToolSpec(
        "read_file",
        "Read a source file at a commit or branch, or just the lines around one line number (e.g. from a stack trace).",
        code.ReadFileInput,
        code.read_file,
    ),
    ToolSpec(
        "resolve_reference",
        "Turn an id the person gave (order id, trace id, URL) into the services, times, traces and log messages about it.",
        reference.ResolveReferenceInput,
        reference.resolve_reference,
    ),
]

BY_NAME: dict[str, ToolSpec] = {t.name: t for t in TOOLS}
