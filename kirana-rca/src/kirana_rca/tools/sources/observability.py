"""Local adapters for logs, metrics and traces: Loki, Prometheus, Tempo.

On GKE: Cloud Logging (LogSource), Managed Prometheus (MetricSource, same PromQL), Tempo or
Cloud Trace (TraceSource). Only these classes would change.
"""

from datetime import UTC, datetime

import httpx

from kirana_rca.tools.sources.base import Alert, LogLine, Series, Span, TraceSummary
from kirana_rca.tools.sources.http import get_json


def _client(
    base_url: str, auth: tuple[str, str] | None, timeout: float, transport: httpx.BaseTransport | None
) -> httpx.Client:
    """Input: base URL, optional basic auth, timeout in seconds, optional transport (tests pass a
    fake one that returns recorded responses). Output: a reusable HTTP client."""
    return httpx.Client(base_url=base_url.rstrip("/"), auth=auth, timeout=timeout, transport=transport)


def _ns(t: datetime) -> int:
    """Input: a datetime. Output: Unix time in nanoseconds (what Loki wants)."""
    return int(t.timestamp() * 1_000_000_000)


def _from_ns(value: str | int) -> datetime:
    """Input: Unix time in nanoseconds. Output: a UTC datetime."""
    return datetime.fromtimestamp(int(value) / 1_000_000_000, UTC)


class LokiLogSource:
    """LogSource backed by Loki's HTTP API."""

    def __init__(
        self,
        base_url: str,
        auth: tuple[str, str] | None,
        timeout: float,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.http = _client(base_url, auth, timeout, transport)

    def query(self, logql: str, start: datetime, end: datetime, limit: int) -> list[LogLine]:
        """Input: LogQL, start / end, limit. Output: matching lines, newest first."""
        body = get_json(
            self.http,
            "/loki/api/v1/query_range",
            {"query": logql, "start": _ns(start), "end": _ns(end), "limit": limit, "direction": "backward"},
            source="loki",
        )
        # Loki groups lines into streams (one per label set); flatten them into one list.
        lines = [
            LogLine(time=_from_ns(ts), labels=stream["stream"], line=text)
            for stream in body["data"]["result"]
            for ts, text in stream["values"]
        ]
        lines.sort(key=lambda line: line.time, reverse=True)
        return lines[:limit]


class PrometheusMetricSource:
    """MetricSource backed by Prometheus' HTTP API."""

    def __init__(
        self,
        base_url: str,
        auth: tuple[str, str] | None,
        timeout: float,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.http = _client(base_url, auth, timeout, transport)

    def query_range(self, promql: str, start: datetime, end: datetime, step_seconds: int) -> list[Series]:
        """Input: PromQL, start / end, step in seconds. Output: one Series per label set."""
        body = get_json(
            self.http,
            "/api/v1/query_range",
            {"query": promql, "start": start.timestamp(), "end": end.timestamp(), "step": step_seconds},
            source="prometheus",
        )
        return [
            Series(
                labels=item["metric"],
                points=[(datetime.fromtimestamp(float(t), UTC), float(v)) for t, v in item["values"]],
            )
            for item in body["data"]["result"]
        ]

    def alerts(self) -> list[Alert]:
        """Input: none. Output: every alert currently pending or firing, with its annotations."""
        body = get_json(self.http, "/api/v1/rules", {"type": "alert"}, source="prometheus")
        found = []
        # Rules are in groups; each rule lists its active alerts (one per label set).
        for group in body["data"]["groups"]:
            for rule in group["rules"]:
                for alert in rule.get("alerts", []):
                    active = alert.get("activeAt")
                    found.append(
                        Alert(
                            name=rule["name"],
                            state=alert["state"],
                            labels=alert.get("labels", {}),
                            annotations=alert.get("annotations", {}),
                            active_since=datetime.fromisoformat(active.replace("Z", "+00:00"))
                            if active
                            else None,
                            value=str(alert.get("value", "")),
                        )
                    )
        return found


class TempoTraceSource:
    """TraceSource backed by Tempo's HTTP API."""

    def __init__(
        self,
        base_url: str,
        auth: tuple[str, str] | None,
        timeout: float,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.http = _client(base_url, auth, timeout, transport)

    def search(self, traceql: str, start: datetime, end: datetime, limit: int) -> list[TraceSummary]:
        """Input: TraceQL, start / end, limit. Output: matching traces, newest first."""
        body = get_json(
            self.http,
            "/api/search",
            {"q": traceql, "start": int(start.timestamp()), "end": int(end.timestamp()), "limit": limit},
            source="tempo",
        )
        traces = [
            TraceSummary(
                trace_id=t["traceID"],
                root_service=t.get("rootServiceName", ""),
                root_name=t.get("rootTraceName", ""),
                start=_from_ns(t.get("startTimeUnixNano", 0)),
                duration_ms=float(t.get("durationMs", 0)),
            )
            for t in body.get("traces", [])
        ]
        traces.sort(key=lambda t: t.start, reverse=True)
        return traces

    def get_trace(self, trace_id: str) -> list[Span]:
        """Input: a trace id. Output: all its spans (empty when Tempo doesn't have it)."""
        body = get_json(self.http, f"/api/v2/traces/{trace_id}", source="tempo", not_found_is_none=True)
        if body is None:
            return []
        spans = []
        # OTLP JSON: resource (which service) → scope → spans.
        for resource in body.get("trace", {}).get("resourceSpans", []):
            res_attrs = _attributes(resource.get("resource", {}).get("attributes", []))
            for scope in resource.get("scopeSpans", []):
                for s in scope.get("spans", []):
                    start_ns, end_ns = int(s["startTimeUnixNano"]), int(s["endTimeUnixNano"])
                    spans.append(
                        Span(
                            span_id=s["spanId"],
                            parent_id=s.get("parentSpanId", ""),
                            service=res_attrs.get("service.name", "?"),
                            name=s["name"],
                            start=_from_ns(start_ns),
                            duration_ms=(end_ns - start_ns) / 1_000_000,
                            error=s.get("status", {}).get("code") == "STATUS_CODE_ERROR",
                            attributes={**_attributes(s.get("attributes", [])), **_pod(res_attrs)},
                        )
                    )
        return spans


def _attributes(items: list[dict[str, object]]) -> dict[str, str]:
    """Input: OTLP attributes ([{"key": k, "value": {"stringValue": v}}]). Output: {k: v} as strings."""
    out = {}
    for item in items:
        value = item.get("value", {})
        if isinstance(value, dict) and value:
            out[str(item["key"])] = str(next(iter(value.values())))
    return out


def _pod(resource_attrs: dict[str, str]) -> dict[str, str]:
    """Input: a span's resource attributes. Output: just the pod name, if known (added by Alloy)."""
    pod = resource_attrs.get("k8s.pod.name")
    return {"k8s.pod.name": pod} if pod else {}
