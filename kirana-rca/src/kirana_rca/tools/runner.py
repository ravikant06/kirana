"""run_tool: the one way every tool is called (by the agent, the MCP server and tests).

It does the same five things for every tool, so no tool can forget them:
1. validate the input against the tool's input schema,
2. call the tool, turning any error into a failed ToolResult (the model can read it),
3. redact secrets from the output,
4. keep the output under the size limit (and say what was left out),
5. log start / end with duration, size and outcome.
"""

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from kirana_rca.tools.context import ToolContext
from kirana_rca.tools.models import ToolResult
from kirana_rca.tools.redact import redact
from kirana_rca.tools.sources.http import SourceError

log = logging.getLogger(__name__)


@dataclass
class ToolSpec:
    """A tool's definition.

    name:        what the model calls it ("search_logs").
    description: what it answers, for the model (becomes the tool description in the LLM call).
    input_model: the Pydantic class of its arguments (becomes the tool's JSON schema).
    fn:          the function: fn(ctx, args) -> ToolResult.
    """

    name: str
    description: str
    input_model: type[BaseModel]
    fn: Callable[[ToolContext, Any], ToolResult]


def run_tool(spec: ToolSpec, ctx: ToolContext, raw_args: dict[str, Any]) -> ToolResult:
    """Call one tool safely.

    Input:  spec (which tool), ctx (sources, window, limits), raw_args (arguments as a dict, e.g.
            from the model's tool call).
    Output: a ToolResult that is always redacted and under ctx.max_chars; on any failure a
            ToolResult with `error` set. Never raises.
    """
    started = time.monotonic()
    log.info("tool start", extra={"tool": spec.name, "args": redact(raw_args)})

    # 1. Validate the arguments: a clear message helps the model correct its call.
    try:
        args = spec.input_model.model_validate(raw_args)
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(map(str, err['loc']))}: {err['msg']}" for err in e.errors())
        return _finish(spec, ToolResult.failed(spec.name, f"invalid arguments: {problems}"), started)

    # 2. Call the tool. Known failures read cleanly; unknown ones are logged with the stack trace.
    try:
        result = spec.fn(ctx, args)
    except (SourceError, ValueError, FileNotFoundError) as e:
        result = ToolResult.failed(spec.name, short_error(e))
    except Exception as e:
        log.exception("tool crashed", extra={"tool": spec.name})
        result = ToolResult.failed(spec.name, f"{type(e).__name__}: {short_error(e)}")

    # 3. Redact every string in the result, the error text included.
    result = ToolResult(
        tool=result.tool,
        summary=redact(result.summary),
        data=redact(result.data),
        notes=redact(result.notes),
        error=redact(result.error) if result.error else None,
    )
    # 4. Keep it under the size limit.
    result = fit(result, ctx.max_chars)
    return _finish(spec, result, started)


def _finish(spec: ToolSpec, result: ToolResult, started: float) -> ToolResult:
    """Log the end of a tool call. Input: spec, the result, start time. Output: the same result."""
    log.info(
        "tool done",
        extra={
            "tool": spec.name,
            "ok": result.error is None,
            "duration_ms": round((time.monotonic() - started) * 1000),
            "chars": len(result.model_dump_json()),
            "summary": result.summary[:200],
        },
    )
    return result


def short_error(e: BaseException) -> str:
    """Make an exception's text fit for the model.

    Input:  an exception (a Kubernetes API error's text can hold full HTTP headers and body).
    Output: its first line, at most 300 characters.
    """
    text = str(e).strip()
    first = text.splitlines()[0] if text else type(e).__name__
    return first[:300]


def fit(result: ToolResult, max_chars: int) -> ToolResult:
    """Shrink a result until it fits in max_chars. Guaranteed: the result is never bigger.

    Input:  a result, the limit in characters.
    Output: the result, shrunk in three steps until it fits; every cut is noted so the model
            knows something was left out:
            1. halve the longest top-level lists (keeps the first, most important, items),
            2. cut long top-level strings,
            3. last resort (big nested data, e.g. a whole Kubernetes object): the data as JSON
               text, cut until everything fits.
    Size is always measured on what the model receives: summary + data + notes, notes included.
    """
    data: Any = json.loads(json.dumps(result.data, default=str))  # a deep copy we can shrink
    original_counts: dict[str, int] = {}  # list key -> items before cutting (one note each)
    extra_notes: list[str] = []  # notes from steps 2 and 3

    def notes() -> list[str]:
        """The notes as they stand: the tool's own, one per cut list, then the other cuts."""
        cut_lists = [
            f"{count - len(data[key])} of {count} items in '{key}' not shown"
            for key, count in original_counts.items()
        ]
        return list(result.notes) + cut_lists + extra_notes

    def size() -> int:
        """The result's size as the model would receive it."""
        return len(json.dumps({"summary": result.summary, "data": data, "notes": notes()}, default=str))

    # 1. Halve the longest top-level list until it fits, or no list has more than one item.
    while size() > max_chars:
        lists = [(k, v) for k, v in data.items() if isinstance(v, list) and len(v) > 1]
        if not lists:
            break
        key, items = max(lists, key=lambda kv: len(json.dumps(kv[1], default=str)))
        original_counts.setdefault(key, len(items))
        data[key] = items[: len(items) // 2]

    # 2. Still too big (one huge string, e.g. a diff): cut long top-level strings.
    if size() > max_chars:
        for key, value in data.items():
            if isinstance(value, str) and len(value) > max_chars // 4:
                data[key] = value[: max_chars // 4] + " …[cut]"
                extra_notes.append(f"'{key}' cut to {max_chars // 4} characters")

    # 3. Last resort: nested data steps 1-2 can't shrink. Keep it as JSON text, cut until it fits
    #    (stored inside a string its quotes get escaped, so measure, don't estimate).
    if size() > max_chars:
        text = json.dumps(data, default=str)
        room = max_chars
        extra_notes.append(f"data was {len(text)} characters; cut to fit")
        data = {"truncated_json": text[:room] + " …[cut]"}
        while size() > max_chars and room > 0:
            room = int(room * 0.8)
            data = {"truncated_json": text[:room] + " …[cut]"}
        if size() > max_chars:  # even empty data is too big: only the summary and notes remain
            data = {}

    return ToolResult(tool=result.tool, summary=result.summary, data=data, notes=notes(), error=result.error)
