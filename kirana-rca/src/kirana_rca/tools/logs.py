"""Tools that read logs: search_logs, and get_events (Kubernetes events, kept in Loki).

Both GROUP lines instead of returning them raw: "Redis command timed out ×412 (first 14:02,
last 14:31)" tells the model more, in fewer tokens, than 412 copies of the line.
"""

import json
from typing import Any, Literal

from pydantic import Field

from kirana_rca.tools.common import WindowArgs, hhmm, message_pattern, service_entry, window
from kirana_rca.tools.context import ToolContext
from kirana_rca.tools.models import ToolResult
from kirana_rca.tools.sources.base import LogLine

# How many lines to read before grouping, and how many groups to show.
_READ_LINES = 1000
_SHOW_GROUPS = 15

# --- search_logs ------------------------------------------------------------------------------


class SearchLogsInput(WindowArgs):
    service: str | None = Field(
        None, description="A catalog service name; its log selector is used. Omit to search all namespaces."
    )
    level: Literal["error", "warn", "info"] | None = Field(
        None, description="Minimum level: 'error' = errors only, 'warn' = warnings and errors."
    )
    contains: str | None = Field(
        None, description="Text the line must contain (case-sensitive), e.g. 'timed out' or an order id."
    )


def search_logs(ctx: ToolContext, args: SearchLogsInput) -> ToolResult:
    """Find log lines and group them by message.

    Input:  ctx, args (service, minimum level, text, window).
    Output: ToolResult: message groups with count, level, first / last seen, pods, one example;
            sorted by count. The summary names the biggest groups.
    """
    w = window(ctx, args)
    logql = _build_logql(ctx, args)
    lines = ctx.logs.query(logql, w.start, w.end, _READ_LINES)

    groups = _group(lines)
    shown = groups[:_SHOW_GROUPS]
    notes = [f"window: {hhmm(w.start)} to {hhmm(w.end)}", f"query: {logql}"]
    if len(lines) == _READ_LINES:
        notes.append(f"read the newest {_READ_LINES} lines only; older lines not counted")
    if len(groups) > _SHOW_GROUPS:
        notes.append(f"{len(groups) - _SHOW_GROUPS} smaller message groups not shown")

    if not lines:
        return ToolResult(
            tool="search_logs", summary="no matching log lines", data={"groups": []}, notes=notes
        )
    top = "; ".join(f"'{g['pattern'][:80]}' ×{g['count']}" for g in shown[:3])
    return ToolResult(
        tool="search_logs",
        summary=f"{len(lines)} lines in {len(groups)} message groups; top: {top}",
        data={"groups": shown, "lines_read": len(lines)},
        notes=notes,
    )


def _build_logql(ctx: ToolContext, args: SearchLogsInput) -> str:
    """Build the LogQL query.

    Input:  ctx (for the catalog and default namespaces), args.
    Output: e.g. '{namespace="kirana", app="backend", component="worker", level=~"ERROR|WARN|WARNING"} |= "timed out"'.
    """
    # The stream selector: the service's own (from the catalog), or every default namespace.
    if args.service:
        selector = str(service_entry(ctx, args.service).get("signals", {}).get("logs", ""))
        if not selector:
            raise ValueError(f"{args.service} has no log selector in the catalog (logs may not be in Loki)")
        selector = selector.strip().rstrip("}")
    else:
        selector = '{namespace=~"' + "|".join(ctx.namespaces) + '"'

    # The level is a Loki label (added by Alloy from the JSON line).
    levels = {"error": "ERROR", "warn": "ERROR|WARN|WARNING", "info": "ERROR|WARN|WARNING|INFO"}
    if args.level:
        selector += f', level=~"{levels[args.level]}"'
    query = selector + "}"

    # A plain text filter on the line.
    if args.contains:
        query += " |= " + json.dumps(args.contains)
    return query


def _group(lines: list[LogLine]) -> list[dict[str, Any]]:
    """Group lines by message pattern.

    Input:  log lines (newest first).
    Output: one dict per pattern: pattern, count, level, first / last seen, pods, an example,
            the error type when there is one; biggest group first.
    """
    groups: dict[str, dict[str, Any]] = {}
    for line in lines:
        message, error_type = _message(line.line)
        key = message_pattern(message)
        g = groups.setdefault(
            key,
            {
                "pattern": key,
                "count": 0,
                "level": line.labels.get("level", ""),
                "first": line.time,
                "last": line.time,
                "pods": set(),
                "example": message[:400],
                "error_type": error_type,
            },
        )
        g["count"] += 1
        g["first"] = min(g["first"], line.time)
        g["last"] = max(g["last"], line.time)
        if pod := line.labels.get("pod"):
            g["pods"].add(pod)

    # Make the groups JSON-friendly and sort by size.
    out = []
    for g in sorted(groups.values(), key=lambda g: g["count"], reverse=True):
        out.append({**g, "first": hhmm(g["first"]), "last": hhmm(g["last"]), "pods": sorted(g["pods"])[:5]})
    return out


def _message(raw: str) -> tuple[str, str]:
    """Pull the readable message out of a log line.

    Input:  the raw line (an ECS JSON object for our services, plain text otherwise).
    Output: (message, error type or ""). For JSON: the "message" field, plus the exception's
            type and first stack line, since that is usually where the cause is.
    """
    try:
        obj = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return raw.strip(), ""
    if not isinstance(obj, dict):
        return raw.strip(), ""
    message = str(obj.get("message") or obj.get("msg") or raw)
    error: dict[str, Any] = obj["error"] if isinstance(obj.get("error"), dict) else {}
    error_type = str(error.get("type", ""))
    if error_type:
        # The first lines of the stack trace say where it was thrown.
        stack = str(error.get("stack_trace", "")).splitlines()[:3]
        message = f"{message} | {error_type}: {error.get('message', '')} | {' / '.join(s.strip() for s in stack[1:])}"
    return message, error_type


# --- get_events -------------------------------------------------------------------------------


class GetEventsInput(WindowArgs):
    object_name: str | None = Field(
        None, description="Only events about objects whose name contains this, e.g. 'backend-worker'."
    )
    reason: str | None = Field(
        None, description="Only this reason, e.g. 'BackOff', 'Killing', 'ScalingReplicaSet', 'Unhealthy'."
    )
    warnings_only: bool = Field(False, description="Only events of type Warning.")


def get_events(ctx: ToolContext, args: GetEventsInput) -> ToolResult:
    """What Kubernetes did: scaled, killed, restarted, failed probes, scheduled (kept 7 days in Loki).

    Input:  ctx, args (object name, reason, warnings only, window).
    Output: ToolResult: events grouped by (reason, object, message) with count and first / last seen.
    """
    w = window(ctx, args)
    query = '{job="kubernetes-events", namespace=~"' + "|".join(ctx.namespaces) + '"}'
    # Filter in Loki, so a rare event isn't lost among the newest 1000 lines. Event lines are
    # compact JSON ('"reason":"BackOff"'); the checks after parsing below stay as a safety net.
    if args.object_name:
        query += " |= " + json.dumps(args.object_name)
    if args.reason:
        query += " |= " + json.dumps(f'"reason":"{args.reason}"')
    if args.warnings_only:
        query += " |= " + json.dumps('"type":"Warning"')
    lines = ctx.logs.query(query, w.start, w.end, _READ_LINES)

    # Each line is one event as JSON: reason, kind, name, msg, type.
    groups: dict[tuple[str, str, str], dict[str, Any]] = {}
    for line in lines:
        try:
            event = json.loads(line.line)
        except json.JSONDecodeError:
            continue
        if args.reason and event.get("reason") != args.reason:
            continue
        if args.warnings_only and event.get("type") != "Warning":
            continue
        obj = f"{event.get('kind', '?')}/{event.get('name', '?')}"
        key = (event.get("reason", ""), obj, message_pattern(event.get("msg", "")))
        g = groups.setdefault(
            key,
            {
                "reason": key[0],
                "object": obj,
                "namespace": line.labels.get("namespace", ""),
                "type": event.get("type", ""),
                "message": event.get("msg", "")[:300],
                "count": 0,
                "first": line.time,
                "last": line.time,
            },
        )
        g["count"] += 1
        g["first"], g["last"] = min(g["first"], line.time), max(g["last"], line.time)

    # Oldest first: events read as a story of what happened.
    events = sorted(groups.values(), key=lambda g: g["first"])
    events = [{**g, "first": hhmm(g["first"]), "last": hhmm(g["last"])} for g in events]
    if not events:
        return ToolResult(tool="get_events", summary="no matching Kubernetes events", data={"events": []})
    warnings = sum(1 for e in events if e["type"] == "Warning")
    latest = "; ".join(f"{e['reason']} {e['object']}" for e in events[-3:])
    return ToolResult(
        tool="get_events",
        summary=f"{len(events)} event groups ({warnings} warnings); latest: {latest}",
        data={"events": events},
        notes=[f"window: {hhmm(w.start)} to {hhmm(w.end)}"],
    )
