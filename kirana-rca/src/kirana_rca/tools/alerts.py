"""Tools about alerts and the team's knowledge: list_alerts, get_service, get_runbook."""

from typing import Any

from pydantic import BaseModel, Field

from kirana_rca.tools.common import ago, catalog_services, hhmm, service_entry
from kirana_rca.tools.context import ToolContext
from kirana_rca.tools.models import ToolResult

# --- list_alerts ------------------------------------------------------------------------------


class ListAlertsInput(BaseModel):
    include_pending: bool = Field(
        True, description="Also list alerts whose condition is true but not yet for long enough."
    )


def list_alerts(ctx: ToolContext, args: ListAlertsInput) -> ToolResult:
    """What is alerting right now.

    Input:  ctx, args.include_pending.
    Output: ToolResult: each alert's name, state, severity, service, since when, summary, runbook.
    """
    alerts = [a for a in ctx.metrics.alerts() if args.include_pending or a.state == "firing"]
    # Firing first, then the oldest first (the oldest is often the first thing that broke).
    alerts.sort(key=lambda a: (a.state != "firing", a.active_since or ctx.window.end))

    rows = [
        {
            "name": a.name,
            "state": a.state,
            "severity": a.labels.get("severity", ""),
            "service": a.labels.get("service", ""),
            "since": hhmm(a.active_since),
            "summary": a.annotations.get("summary", ""),
            "runbook": a.annotations.get("runbook", ""),
            "labels": {k: v for k, v in a.labels.items() if k not in ("alertname", "severity", "service")},
        }
        for a in alerts
    ]
    if not rows:
        return ToolResult(tool="list_alerts", summary="no alerts firing or pending", data={"alerts": []})

    firing = sum(1 for a in alerts if a.state == "firing")
    top = ", ".join(
        f"{a.name} ({a.labels.get('service', '?')}, {a.state} since {ago(a.active_since)})"
        for a in alerts[:3]
    )
    return ToolResult(
        tool="list_alerts",
        summary=f"{firing} firing, {len(alerts) - firing} pending: {top}",
        data={"alerts": rows},
    )


# --- get_service ------------------------------------------------------------------------------


class GetServiceInput(BaseModel):
    name: str = Field(
        description="A service name from the catalog, e.g. 'backend-web', 'postgres', 'payment-mock'."
    )


def get_service(ctx: ToolContext, args: GetServiceInput) -> ToolResult:
    """One service from the catalog: what it is, what it depends on, where its signals are.

    Input:  ctx, args.name.
    Output: ToolResult with the service's description, dependencies (and what happens when each
            is down), Kafka topics, signal selectors, alerts and runbooks. Unknown names fail
            with the nearest known names.
    """
    entry = service_entry(ctx, args.name)
    depends = entry.get("depends_on") or {}

    # Which other services depend on this one (the blast radius when it breaks).
    used_by = [
        name for name, other in catalog_services(ctx).items() if args.name in (other.get("depends_on") or {})
    ]

    data: dict[str, Any] = {
        "name": args.name,
        "kind": entry.get("kind", ""),
        "deployment": entry.get("deployment", ""),
        "description": entry.get("description", ""),
        "depends_on": depends,
        "used_by": used_by,
        "consumes": entry.get("consumes", []),
        "produces": entry.get("produces", []),
        "signals": entry.get("signals", {}),
        "alerts": entry.get("alerts", []),
        "runbooks": [f"docs/runbooks/{a}.md" for a in entry.get("alerts", [])],
    }
    summary = f"{args.name} ({data['kind']}): depends on {', '.join(depends) or 'nothing'}; used by {', '.join(used_by) or 'nobody'}"
    return ToolResult(tool="get_service", summary=summary, data=data)


# --- get_runbook ------------------------------------------------------------------------------


class GetRunbookInput(BaseModel):
    alert_name: str = Field(description="The alert's name, e.g. 'OutboxBacklogStuck'.")


def get_runbook(ctx: ToolContext, args: GetRunbookInput) -> ToolResult:
    """The team's runbook for one alert: what it means, how to check, how to fix.

    Input:  ctx, args.alert_name.
    Output: ToolResult with the runbook's Markdown, or a note that none exists.
    """
    text = ctx.knowledge.runbook(args.alert_name)
    if text is None:
        return ToolResult(tool="get_runbook", summary=f"no runbook for {args.alert_name}", data={})
    first_line = next((line for line in text.splitlines() if line.startswith("**Means:**")), "")
    return ToolResult(
        tool="get_runbook",
        summary=f"runbook {args.alert_name}: {first_line.removeprefix('**Means:**').strip()[:160]}",
        data={"alert": args.alert_name, "markdown": text},
    )
