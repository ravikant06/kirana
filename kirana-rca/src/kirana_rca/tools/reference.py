"""resolve_reference: turn an id the person pasted into where to look.

An order id is on every log line about that order (K5: order.id in the MDC, stored by Loki as
structured metadata `order_id`); a trace id leads to its trace in Tempo. Never the shop's tables:
the agent reads the platform's evidence, not its data.
"""

import json
import re
from datetime import timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from kirana_rca.tools.common import hhmm, message_pattern
from kirana_rca.tools.context import ToolContext
from kirana_rca.tools.models import TimeWindow, ToolResult


class ResolveReferenceInput(BaseModel):
    kind: Literal["order_id", "trace_id", "url"] = Field(description="What the value is.")
    value: str = Field(
        description="The value as the person wrote it, e.g. '13704', a 32-hex trace id, or a URL."
    )


def resolve_reference(ctx: ToolContext, args: ResolveReferenceInput) -> ToolResult:
    """Find which services, times and traces an id belongs to.

    Input:  ctx, args (kind, value).
    Output: ToolResult: for an order: services that logged it, first / last seen, trace ids,
            the messages. For a trace: its root, start, duration, errors. For a URL: the id in it,
            then the same.
    """
    if args.kind == "url":
        # /orders/13704 or /products/900001: pull out the id and resolve that.
        match = re.search(r"/orders/(\d+)", args.value)
        if match:
            return _order(ctx, match.group(1))
        return ToolResult(
            tool="resolve_reference", summary=f"no order id in {args.value}", data={"url": args.value}
        )
    if args.kind == "trace_id":
        return _trace(ctx, args.value)
    return _order(ctx, args.value)


def _order(ctx: ToolContext, order_id: str) -> ToolResult:
    """Input: ctx, an order id. Output: what the logs of the last 24 hours say about that order."""
    if not order_id.isdigit():
        raise ValueError(f"an order id is a number, got {order_id!r}")
    # Look back 24 h whatever the investigation window: the order may be older than the incident.
    w = TimeWindow(start=ctx.window.end - timedelta(hours=24), end=ctx.window.end, source="inferred")
    query = '{namespace=~"' + "|".join(ctx.namespaces) + '"} | order_id="' + order_id + '"'
    lines = ctx.logs.query(query, w.start, w.end, 300)
    if not lines:
        return ToolResult(
            tool="resolve_reference", summary=f"no log lines about order {order_id} in 24 h", data={}
        )

    services = sorted(
        {f"{line.labels.get('app', '?')}/{line.labels.get('component', '-')}" for line in lines}
    )
    trace_ids = sorted({tid for line in lines if (tid := line.labels.get("trace_id"))})
    messages: dict[str, dict[str, Any]] = {}
    for line in reversed(lines):  # oldest first: the order's story in sequence
        text = _message(line.line)
        m = messages.setdefault(
            message_pattern(text), {"message": text[:200], "count": 0, "first": hhmm(line.time)}
        )
        m["count"] += 1

    first, last = min(line.time for line in lines), max(line.time for line in lines)
    return ToolResult(
        tool="resolve_reference",
        summary=f"order {order_id}: {len(lines)} log lines from {', '.join(services)}, {hhmm(first)} to {hhmm(last)}, {len(trace_ids)} traces",
        data={
            "order_id": order_id,
            "services": services,
            "first_seen": hhmm(first),
            "last_seen": hhmm(last),
            "trace_ids": trace_ids[:10],
            "messages": list(messages.values())[:20],
        },
    )


def _trace(ctx: ToolContext, trace_id: str) -> ToolResult:
    """Input: ctx, a trace id. Output: the trace's root, time, duration and error spans."""
    spans = ctx.traces.get_trace(trace_id)
    if not spans:
        return ToolResult(tool="resolve_reference", summary=f"trace {trace_id} not found", data={})
    root = min(spans, key=lambda s: s.start)
    errors = sorted({f"{s.service}: {s.name}" for s in spans if s.error})
    services = sorted({s.service for s in spans})
    return ToolResult(
        tool="resolve_reference",
        summary=f"trace {trace_id[:12]}…: {root.service} '{root.name}' at {hhmm(root.start)}, {root.duration_ms:.0f} ms, {len(errors)} error spans",
        data={
            "trace_id": trace_id,
            "root": f"{root.service}: {root.name}",
            "start": hhmm(root.start),
            "duration_ms": round(root.duration_ms),
            "services": services,
            "error_spans": errors[:10],
        },
        notes=["use get_trace for the full tree"],
    )


def _message(raw: str) -> str:
    """Input: a raw log line. Output: its "message" field if it is JSON, else the line."""
    try:
        obj = json.loads(raw)
        return str(obj.get("message", raw)) if isinstance(obj, dict) else raw
    except json.JSONDecodeError:
        return raw
