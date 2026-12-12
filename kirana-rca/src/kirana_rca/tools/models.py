"""The shared shapes of the tools package: time windows and tool results.

Every tool returns a ToolResult: a one-line `summary` (what the model reads first), structured
`data`, and `notes` saying what was left out. A tool never raises to its caller: a failure is a
ToolResult with `error` set, so the model can see it and try something else.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field


class TimeWindow(BaseModel):
    """A time range, always in UTC.

    start / end: the range.
    source:      how it was chosen: "explicit" (the person said it), "inferred", or "default".
    """

    start: datetime
    end: datetime
    source: str = "default"

    @classmethod
    def last(cls, minutes: int, source: str = "default") -> "TimeWindow":
        """A window ending now.

        Input:  minutes (how far back), source (see above).
        Output: TimeWindow from now - minutes to now.
        """
        end = datetime.now(UTC)
        return cls(start=end - timedelta(minutes=minutes), end=end, source=source)

    def minutes(self) -> int:
        """Input: none. Output: the window's length in whole minutes."""
        return int((self.end - self.start).total_seconds() // 60)


class ToolResult(BaseModel):
    """What every tool returns.

    tool:    the tool's name ("search_logs").
    summary: one line the model reads first ("3 message groups, top: 'Redis command timed out' ×412").
    data:    the structured result (lists, counts, examples), already redacted and size-limited.
    notes:   what was left out or assumed ("12 more groups not shown", "window: last 60 min").
    error:   set when the tool failed; summary then says what failed in plain words.
    """

    tool: str
    summary: str
    data: dict[str, Any] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)
    error: str | None = None

    @classmethod
    def failed(cls, tool: str, error: str) -> "ToolResult":
        """A failed result.

        Input:  tool name, error text.
        Output: ToolResult with `error` set and a summary saying the tool failed.
        """
        return cls(tool=tool, summary=f"{tool} failed: {error}", error=error)
