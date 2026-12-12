"""The source interfaces: one per kind of evidence.

Tools talk only to these interfaces, never to Loki, Prometheus or Kubernetes directly. A local
adapter (loki.py, prometheus.py, ...) implements each one; on GKE a Cloud Logging adapter would
implement LogSource, and no tool would change.

Each interface returns plain Python data (small dataclasses), not HTTP responses, so tools and
their tests don't care where the data came from. Tests use fakes that return canned data.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

# --- logs -------------------------------------------------------------------------------------


@dataclass
class LogLine:
    """One log line. time: when it was written. labels: Loki's labels (namespace, pod, level...).
    line: the raw text (for our services, one ECS JSON object)."""

    time: datetime
    labels: dict[str, str]
    line: str


class LogSource(Protocol):
    def query(self, logql: str, start: datetime, end: datetime, limit: int) -> list[LogLine]:
        """Run a log query.

        Input:  logql (the query), start / end (UTC), limit (max lines, newest first).
        Output: the matching lines, newest first.
        """
        ...


# --- metrics and alerts -----------------------------------------------------------------------


@dataclass
class Series:
    """One metric series over time. labels: what identifies it. points: (time, value) pairs."""

    labels: dict[str, str]
    points: list[tuple[datetime, float]]


@dataclass
class Alert:
    """One alert rule that is firing or pending."""

    name: str
    state: str  # "firing" or "pending"
    labels: dict[str, str]  # incl. severity, service
    annotations: dict[str, str]  # incl. summary, runbook
    active_since: datetime | None
    value: str


class MetricSource(Protocol):
    def query_range(self, promql: str, start: datetime, end: datetime, step_seconds: int) -> list[Series]:
        """Run a PromQL query over a time range.

        Input:  promql, start / end (UTC), step_seconds (resolution).
        Output: one Series per label set.
        """
        ...

    def alerts(self) -> list[Alert]:
        """Input: none. Output: every alert rule currently pending or firing."""
        ...


# --- traces -----------------------------------------------------------------------------------


@dataclass
class TraceSummary:
    """One trace found by a search."""

    trace_id: str
    root_service: str
    root_name: str
    start: datetime
    duration_ms: float


@dataclass
class Span:
    """One span of a trace."""

    span_id: str
    parent_id: str  # "" for the root
    service: str
    name: str
    start: datetime
    duration_ms: float
    error: bool
    attributes: dict[str, str] = field(default_factory=dict)


class TraceSource(Protocol):
    def search(self, traceql: str, start: datetime, end: datetime, limit: int) -> list[TraceSummary]:
        """Find traces.

        Input:  traceql (the query), start / end (UTC), limit.
        Output: matching traces, newest first.
        """
        ...

    def get_trace(self, trace_id: str) -> list[Span]:
        """Input: trace_id (32 hex). Output: every span of the trace (empty if not found)."""
        ...


# --- kubernetes -------------------------------------------------------------------------------


class ClusterSource(Protocol):
    def list(self, kind: str, namespace: str, label_selector: str = "") -> list[dict[str, Any]]:
        """List objects of one kind.

        Input:  kind ("Deployment", "Pod", "ReplicaSet", "ConfigMap", "Job"), namespace,
                optional label selector ("app=backend,component=web").
        Output: the objects as plain dicts (the same shape `kubectl get -o json` shows).
        """
        ...

    def get(self, kind: str, namespace: str, name: str) -> dict[str, Any] | None:
        """Input: kind, namespace ("" for cluster-wide kinds like Node), name.
        Output: the object as a dict, or None if it doesn't exist."""
        ...


# --- code and CI ------------------------------------------------------------------------------


@dataclass
class Commit:
    sha: str
    message: str
    author: str
    date: datetime
    files: list[dict[str, Any]]  # each: filename, status, additions, deletions, patch (may be cut)


@dataclass
class CiRun:
    name: str  # the workflow name
    event: str  # push / workflow_dispatch / pull_request
    status: str  # completed / in_progress
    conclusion: str  # success / failure / cancelled / ""
    created: datetime
    url: str
    jobs: list[dict[str, str]]  # each: name, conclusion (a skipped "test" job shows here)


class CodeSource(Protocol):
    def commit(self, sha: str) -> Commit | None:
        """Input: a commit SHA (full or short). Output: the commit, or None if unknown."""
        ...

    def ci_runs(self, sha: str) -> list[CiRun]:
        """Input: a commit SHA. Output: the CI runs for that commit, newest first."""
        ...

    def read_file(self, path: str, ref: str) -> str | None:
        """Input: a repo path, a ref (SHA or branch). Output: the file's text, or None."""
        ...

    def search(self, query: str, ref: str, limit: int) -> list[dict[str, Any]]:
        """Find code.

        Input:  query (text, or a file / class name), ref, limit.
        Output: matches, each: path, and line + text when the match is inside the file.
        """
        ...


# --- knowledge: service catalog and runbooks --------------------------------------------------


class KnowledgeSource(Protocol):
    def catalog(self) -> dict[str, Any]:
        """Input: none. Output: docs/service-catalog.yaml as a dict ({"services": {...}})."""
        ...

    def runbook(self, alert_name: str) -> str | None:
        """Input: an alert name. Output: docs/runbooks/<alert>.md, or None if there is none."""
        ...
