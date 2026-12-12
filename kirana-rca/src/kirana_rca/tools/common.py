"""Small helpers shared by several tools: time windows, catalog lookups, message grouping."""

import difflib
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field, model_validator

from kirana_rca.tools.context import ToolContext
from kirana_rca.tools.models import TimeWindow

# Paths that hold the answers to the incident lab. The code tools refuse them, so the agent is
# never evaluated on answers it read (eval hygiene, see infra/k8s/incidents/README.md).
DENYLIST = ("infra/k8s/incidents/", "docs/stage-14.md", "docs/decisions.md", "kirana-rca/")


# Loki keeps 7 days: a window longer than that can't be answered.
MAX_WINDOW = timedelta(days=7)


class WindowArgs(BaseModel):
    """The time arguments every time-based tool accepts. Give start/end, OR minutes_back, OR none.

    start / end:  an absolute period, e.g. the hour before an incident yesterday.
    minutes_back: the last N minutes up to now.
    none:         the investigation's window (from the question).
    """

    start: datetime | None = Field(
        None,
        description="Start of the period, ISO 8601 UTC, e.g. '2026-12-12T13:30:00Z'. Use with `end` to look at the past.",
    )
    end: datetime | None = Field(
        None, description="End of the period, ISO 8601 UTC. Default with `start`: now."
    )
    minutes_back: int | None = Field(
        None,
        ge=1,
        le=10080,
        description="Instead of start/end: the last N minutes. Default: the investigation's window.",
    )

    @model_validator(mode="after")
    def _check(self) -> "WindowArgs":
        """Reject contradictory or impossible windows with a message the model can act on."""
        if self.end is not None and self.start is None:
            raise ValueError("`end` needs a `start`")
        if self.start is not None and self.minutes_back is not None:
            raise ValueError("give start/end OR minutes_back, not both")
        return self


def window(ctx: ToolContext, args: WindowArgs) -> TimeWindow:
    """Pick the time window for a tool call.

    Input:  ctx (has the investigation's window), args (start / end / minutes_back, all optional).
    Output: start..end if given (end defaults to now), else the last `minutes_back` minutes, else
            the investigation's window. Raises ValueError for an empty, future-only or too-long window.
    """
    if args.start is not None:
        start = _utc(args.start)
        end = _utc(args.end) if args.end is not None else datetime.now(UTC)
        if start >= end:
            raise ValueError(f"start {hhmm(start)} is not before end {hhmm(end)}")
        if start > datetime.now(UTC):
            raise ValueError(f"start {hhmm(start)} is in the future")
        if end - start > MAX_WINDOW:
            raise ValueError("the window is longer than 7 days (logs are kept 7 days)")
        return TimeWindow(start=start, end=end, source="explicit")
    if args.minutes_back:
        return TimeWindow.last(args.minutes_back, source="explicit")
    return ctx.window


def _utc(t: datetime) -> datetime:
    """Input: a datetime, with or without a time zone. Output: it in UTC (no zone = already UTC)."""
    return t.replace(tzinfo=UTC) if t.tzinfo is None else t.astimezone(UTC)


def hhmm(t: datetime | None) -> str:
    """Input: a datetime. Output: "2026-12-12 14:02:31Z" (readable, UTC, no microseconds)."""
    if t is None:
        return "?"
    return t.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%SZ")


def ago(t: datetime | None) -> str:
    """Input: a datetime. Output: how long ago, e.g. "12m ago" or "3h ago"."""
    if t is None:
        return "?"
    seconds = int((datetime.now(UTC) - t).total_seconds())
    if seconds < 3600:
        return f"{max(seconds // 60, 0)}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    return f"{seconds // 86400}d ago"


def parse_k8s_time(value: str | None) -> datetime | None:
    """Input: a Kubernetes timestamp ("2026-12-12T14:02:31Z"). Output: a datetime, or None."""
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def in_window(t: datetime | None, w: TimeWindow) -> bool:
    """Input: a time and a window. Output: True when the time falls inside the window."""
    return t is not None and w.start <= t <= w.end + timedelta(seconds=5)


# --- catalog ----------------------------------------------------------------------------------


def catalog_services(ctx: ToolContext) -> dict[str, dict[str, Any]]:
    """Input: ctx. Output: the catalog's services, by name."""
    services: dict[str, dict[str, Any]] = ctx.knowledge.catalog().get("services", {})
    return services


def service_entry(ctx: ToolContext, name: str) -> dict[str, Any]:
    """Find one service in the catalog.

    Input:  ctx, a service name ("backend-web").
    Output: its catalog entry. Raises ValueError with the nearest names when it doesn't exist,
            so the model can correct itself ("no 'checkout'; did you mean backend-web?").
    """
    services = catalog_services(ctx)
    if name in services:
        return services[name]
    close = difflib.get_close_matches(name, list(services), n=3, cutoff=0.4)
    hint = f"; did you mean {', '.join(close)}?" if close else ""
    raise ValueError(f"no service {name!r} in the catalog{hint} Known: {', '.join(sorted(services))}")


# --- grouping log messages --------------------------------------------------------------------

# Parts of a message that change from line to line but don't change its meaning.
_VARIABLE = [
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<uuid>"),
    (re.compile(r"\b[0-9a-f]{16,}\b", re.I), "<hex>"),
    (re.compile(r"\b\d+(\.\d+)?(ms|s|m|h)?\b"), "<n>"),
]


def message_pattern(message: str) -> str:
    """Turn a message into a pattern so similar lines group together.

    Input:  "Order 13704 placed, but payment unavailable after 503ms".
    Output: "Order <n> placed, but payment unavailable after <n>".
    """
    pattern = message
    for regex, placeholder in _VARIABLE:
        pattern = regex.sub(placeholder, pattern)
    return pattern[:300]
