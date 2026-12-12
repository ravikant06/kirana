"""Tools that read traces: search_traces (find requests), get_trace (one request as a tree)."""

import re
from typing import Any

from pydantic import BaseModel, Field

from kirana_rca.tools.common import WindowArgs, hhmm, window
from kirana_rca.tools.context import ToolContext
from kirana_rca.tools.models import ToolResult
from kirana_rca.tools.sources.base import Span

# --- search_traces ----------------------------------------------------------------------------


class SearchTracesInput(WindowArgs):
    service: str | None = Field(
        None,
        pattern=r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$",
        description="A Kubernetes deployment name, e.g. 'backend-web', 'ai-api'.",
    )

    errors_only: bool = Field(False, description="Only requests with an error (status error or HTTP 5xx).")
    min_duration_ms: int | None = Field(None, ge=1, description="Only requests slower than this.")
    span_name: str | None = Field(
        None, description="Only traces with a span whose name contains this, e.g. 'payment', 'orders'."
    )
    traceql: str | None = Field(
        None, description="Advanced: a full TraceQL query; overrides the fields above."
    )


def search_traces(ctx: ToolContext, args: SearchTracesInput) -> ToolResult:
    """Find slow or failed requests.

    Input:  ctx, args (service, errors only, minimum duration, span name, or raw TraceQL, window).
    Output: ToolResult: matching traces (trace id, root service and span, start, duration).
    """
    w = window(ctx, args)
    query = args.traceql or _build_traceql(args)
    traces = ctx.traces.search(query, w.start, w.end, 20)

    rows: list[dict[str, Any]] = [
        {
            "trace_id": t.trace_id,
            "root": f"{t.root_service}: {t.root_name}",
            "start": hhmm(t.start),
            "duration_ms": round(t.duration_ms),
        }
        for t in traces
    ]
    notes = [f"query: {query}", f"window: {hhmm(w.start)} to {hhmm(w.end)}"]
    if not rows:
        return ToolResult(
            tool="search_traces", summary="no matching traces", data={"traces": []}, notes=notes
        )
    slowest = max(rows, key=lambda r: r["duration_ms"])
    return ToolResult(
        tool="search_traces",
        summary=f"{len(rows)} traces; slowest {slowest['duration_ms']} ms ({slowest['root']}), e.g. {rows[0]['trace_id']}",
        data={"traces": rows},
        notes=notes,
    )


def _build_traceql(args: SearchTracesInput) -> str:
    """Input: the search fields. Output: one TraceQL span set, e.g.
    '{ resource.k8s.deployment.name = "backend-web" && (status = error || span.status =~ "5..") }'."""
    conditions = []
    if args.service:  # already checked to be a plain Kubernetes name (pattern on the field)
        conditions.append(f'resource.k8s.deployment.name = "{args.service}"')
    if args.errors_only:
        # Handled 5xx are marked error since K10; span.status covers older spans too.
        conditions.append('(status = error || span.status =~ "5..")')
    if args.min_duration_ms:
        conditions.append(f"duration > {args.min_duration_ms}ms")
    if args.span_name:
        # The text is matched literally: escape regex characters, then quotes for the string.
        literal = re.escape(args.span_name).replace("\\", "\\\\").replace('"', '\\"')
        conditions.append(f'name =~ ".*{literal}.*"')
    return "{ " + (" && ".join(conditions) or "true") + " }"


# --- get_trace --------------------------------------------------------------------------------


class GetTraceInput(BaseModel):
    trace_id: str = Field(pattern=r"^[0-9a-fA-F]{16,32}$", description="The trace id (32 hex characters).")


def get_trace(ctx: ToolContext, args: GetTraceInput) -> ToolResult:
    """One request as a tree of spans: where the time went and what failed.

    Input:  ctx, args.trace_id.
    Output: ToolResult: the tree as indented lines ("+12ms 1518ms  backend-web  HTTP POST
            payment-mock  ERROR"), total duration, error spans, the slowest span.
    """
    spans = ctx.traces.get_trace(args.trace_id)
    if not spans:
        return ToolResult(tool="get_trace", summary=f"trace {args.trace_id} not found", data={})

    t0 = min(s.start for s in spans)
    by_id = {s.span_id: s for s in spans}
    # Children per parent; a span whose parent isn't in the trace counts as a root.
    children: dict[str, list[Span]] = {}
    for s in spans:
        parent = s.parent_id if s.parent_id in by_id else ""
        children.setdefault(parent, []).append(s)

    lines: list[str] = []

    def walk(parent: str, depth: int) -> None:
        """Add the children of `parent` to `lines`, in start order, indented by depth."""
        for s in sorted(children.get(parent, []), key=lambda x: x.start):
            offset = (s.start - t0).total_seconds() * 1000
            where = s.attributes.get("k8s.pod.name") or s.service
            mark = "  ERROR" if s.error else ""
            extra = (
                s.attributes.get("db.query.text")
                or s.attributes.get("jdbc.query[0]")
                or s.attributes.get("http.url")
                or ""
            )
            lines.append(
                f"+{offset:.0f}ms {s.duration_ms:.0f}ms {'  ' * depth}{s.name}  [{where}]{mark}{'  | ' + extra[:80] if extra else ''}"
            )
            walk(s.span_id, depth + 1)

    walk("", 0)

    root = min(spans, key=lambda s: s.start)
    errors = [s for s in spans if s.error]
    slowest = max((s for s in spans if s is not root), key=lambda s: s.duration_ms, default=root)
    data: dict[str, Any] = {
        "trace_id": args.trace_id,
        "root": f"{root.service}: {root.name}",
        "duration_ms": round(root.duration_ms),
        "spans": len(spans),
        "error_spans": [f"{s.service}: {s.name}" for s in errors][:10],
        "slowest_span": f"{slowest.name} ({slowest.service}) {slowest.duration_ms:.0f} ms",
        "tree": lines,
    }
    return ToolResult(
        tool="get_trace",
        summary=f"{data['root']} {data['duration_ms']} ms, {len(spans)} spans, {len(errors)} errors; slowest: {data['slowest_span']}",
        data=data,
    )
