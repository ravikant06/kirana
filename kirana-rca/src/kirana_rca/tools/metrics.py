"""query_metrics: run a PromQL query over a window and SUMMARIZE each series.

The model doesn't need 240 data points; it needs: what is it now, what was it, when did it change.
So each series becomes first / last / min / max, a trend, and when it first crossed a threshold.
"""

import math
from typing import Any

from pydantic import Field

from kirana_rca.tools.common import WindowArgs, hhmm, window
from kirana_rca.tools.context import ToolContext
from kirana_rca.tools.models import ToolResult
from kirana_rca.tools.sources.base import Series

_SHOW_SERIES = 10


class QueryMetricsInput(WindowArgs):
    promql: str = Field(
        description="A PromQL query, e.g. 'sum by (consumergroup) (kafka_consumergroup_lag)'."
    )
    threshold: float | None = Field(
        None, description="Optional: report when each series first went above this value."
    )


def query_metrics(ctx: ToolContext, args: QueryMetricsInput) -> ToolResult:
    """Run PromQL over a window and summarize each series.

    Input:  ctx, args (promql, optional threshold, window).
    Output: ToolResult: per series its labels, first, last, min, max, trend (up / down / flat),
            and (with a threshold) when it first went above it. Biggest series first.
    """
    w = window(ctx, args)
    # About 60 points per series whatever the window length (at least one per 15 s scrape).
    step = max(15, int((w.end - w.start).total_seconds() // 60))
    series = ctx.metrics.query_range(args.promql, w.start, w.end, step)

    # Prometheus returns NaN for "no value" (e.g. a latency quantile with no requests): drop those
    # points; a series with no numbers left is reported in a note, not summarized as 0 or NaN.
    numeric = [Series(s.labels, [(t, v) for t, v in s.points if math.isfinite(v)]) for s in series]
    empty = sum(1 for s in numeric if not s.points)
    rows = [_summarize(s, args.threshold) for s in numeric if s.points]
    rows.sort(key=lambda r: r["max"], reverse=True)
    notes = [f"window: {hhmm(w.start)} to {hhmm(w.end)}, step {step}s"]
    if empty:
        notes.append(f"{empty} series had no numeric values (NaN: e.g. no traffic) and are not shown")
    if len(rows) > _SHOW_SERIES:
        notes.append(f"{len(rows) - _SHOW_SERIES} smaller series not shown")

    if not rows:
        return ToolResult(
            tool="query_metrics",
            summary="no data for this query in the window",
            data={"series": []},
            notes=notes,
        )
    top = rows[0]
    return ToolResult(
        tool="query_metrics",
        summary=f"{len(rows)} series; top {top['labels'] or '{}'}: now {top['last']}, max {top['max']}, {top['trend']}",
        data={"series": rows[:_SHOW_SERIES]},
        notes=notes,
    )


def _summarize(s: Series, threshold: float | None) -> dict[str, Any]:
    """Input: one series, optional threshold. Output: its summary (see query_metrics)."""
    values = [v for _, v in s.points]
    first, last = values[0], values[-1]
    # "up" / "down" when the change is more than 10% of the range, else "flat".
    spread = max(values) - min(values)
    trend = "flat" if spread == 0 or abs(last - first) < 0.1 * spread else ("up" if last > first else "down")

    row: dict[str, Any] = {
        "labels": s.labels,
        "first": _round(first),
        "last": _round(last),
        "min": _round(min(values)),
        "max": _round(max(values)),
        "trend": trend,
        "points": len(values),
    }
    if threshold is not None:
        crossed = next((t for t, v in s.points if v > threshold), None)
        row["first_above_threshold"] = hhmm(crossed) if crossed else "never"
    return row


def _round(value: float) -> float:
    """Input: a number. Output: it rounded to a readable precision (3 significant decimals)."""
    return round(value, 3) if abs(value) < 1000 else round(value)
