"""Fake data sources for unit tests: they return canned data and remember what they were asked.

Each fake implements one interface from kirana_rca.tools.sources.base, so tools can't tell the
difference. `make_context` builds a ToolContext from them.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from kirana_rca.tools.context import ToolContext
from kirana_rca.tools.models import TimeWindow
from kirana_rca.tools.sources.base import Alert, CiRun, Commit, LogLine, Series, Span, TraceSummary

NOW = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)


def at(minutes_ago: float) -> datetime:
    """Input: minutes before NOW. Output: that time."""
    return NOW - timedelta(minutes=minutes_ago)


class FakeLogs:
    def __init__(self, lines: list[LogLine] | None = None) -> None:
        self.lines = lines or []
        self.queries: list[str] = []  # every LogQL query asked, for assertions

    def query(self, logql: str, start: datetime, end: datetime, limit: int) -> list[LogLine]:
        self.queries.append(logql)
        return self.lines[:limit]


class FakeMetrics:
    def __init__(self, series: list[Series] | None = None, alerts: list[Alert] | None = None) -> None:
        self.series = series or []
        self._alerts = alerts or []
        self.queries: list[str] = []

    def query_range(self, promql: str, start: datetime, end: datetime, step_seconds: int) -> list[Series]:
        self.queries.append(promql)
        return self.series

    def alerts(self) -> list[Alert]:
        return self._alerts


class FakeTraces:
    def __init__(self, found: list[TraceSummary] | None = None, spans: list[Span] | None = None) -> None:
        self.found = found or []
        self.spans = spans or []
        self.queries: list[str] = []

    def search(self, traceql: str, start: datetime, end: datetime, limit: int) -> list[TraceSummary]:
        self.queries.append(traceql)
        return self.found

    def get_trace(self, trace_id: str) -> list[Span]:
        return self.spans


class FakeCluster:
    def __init__(self, objects: dict[str, list[dict[str, Any]]] | None = None) -> None:
        self.objects = objects or {}  # kind -> objects (any namespace)

    def list(self, kind: str, namespace: str, label_selector: str = "") -> list[dict[str, Any]]:
        return [
            o for o in self.objects.get(kind, []) if o["metadata"].get("namespace", namespace) == namespace
        ]

    def get(self, kind: str, namespace: str, name: str) -> dict[str, Any] | None:
        return next((o for o in self.list(kind, namespace) if o["metadata"]["name"] == name), None)


class FakeCode:
    def __init__(
        self,
        commit: Commit | None = None,
        runs: list[CiRun] | None = None,
        files: dict[str, str] | None = None,
    ) -> None:
        self._commit, self.runs, self.files = commit, runs or [], files or {}

    def commit(self, sha: str) -> Commit | None:
        return self._commit

    def ci_runs(self, sha: str) -> list[CiRun]:
        return self.runs

    def read_file(self, path: str, ref: str) -> str | None:
        return self.files.get(path)

    def search(self, query: str, ref: str, limit: int) -> list[dict[str, Any]]:
        return [{"path": p} for p in self.files if query.lower() in p.lower()][:limit]


CATALOG: dict[str, Any] = {
    "services": {
        "backend-web": {
            "kind": "deployment",
            "deployment": "kirana/backend-web",
            "description": "the API",
            "depends_on": {"postgres": {}, "redis": {}},
            "signals": {"logs": '{namespace="kirana", app="backend", component="web"}'},
            "alerts": ["CheckoutFailing"],
        },
        "backend-worker": {
            "kind": "deployment",
            "deployment": "kirana/backend-worker",
            "depends_on": {"postgres": {}, "kafka": {}},
            "signals": {"logs": '{namespace="kirana", app="backend", component="worker"}'},
        },
        "postgres": {"kind": "external-infra", "where": "docker-compose"},
        "redis": {"kind": "external-infra", "where": "docker-compose"},
    }
}


class FakeKnowledge:
    def __init__(self, runbooks: dict[str, str] | None = None) -> None:
        self.runbooks = runbooks or {}

    def catalog(self) -> dict[str, Any]:
        return CATALOG

    def runbook(self, alert_name: str) -> str | None:
        return self.runbooks.get(alert_name)


def make_context(**sources: Any) -> ToolContext:
    """Build a ToolContext from fakes; any fake not given is an empty one.

    Input:  keyword fakes (logs=..., metrics=..., ...).
    Output: a ToolContext with a fixed window (the hour before NOW) and a small size limit.
    """
    return ToolContext(
        logs=sources.get("logs", FakeLogs()),
        metrics=sources.get("metrics", FakeMetrics()),
        traces=sources.get("traces", FakeTraces()),
        cluster=sources.get("cluster", FakeCluster()),
        code=sources.get("code", FakeCode()),
        knowledge=sources.get("knowledge", FakeKnowledge()),
        window=TimeWindow(start=at(60), end=NOW),
        max_chars=sources.get("max_chars", 12000),
    )
