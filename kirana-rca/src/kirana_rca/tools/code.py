"""Tools that read code and CI: get_commit, get_ci_runs, search_code, read_file.

All of them refuse the paths that hold the incident lab's answers (common.DENYLIST).
"""

import posixpath
from typing import Any

from pydantic import BaseModel, Field

from kirana_rca.tools.common import DENYLIST, hhmm
from kirana_rca.tools.context import ToolContext
from kirana_rca.tools.models import ToolResult


def normalize_path(path: str) -> str:
    """Input: a repo path as given ("./docs/../infra/x", "/infra/x"). Output: its plain form ("infra/x")."""
    return posixpath.normpath(path.strip()).lstrip("/")


def _denied(path: str) -> bool:
    """May the agent NOT read this path? (eval hygiene)

    Input:  a repo path, in any spelling.
    Output: True for the answer paths, and for anything outside the repository ("../x").
            The path is normalized first, so "./infra/..." or "docs/../infra/..." can't slip past.
    """
    clean = normalize_path(path)
    if clean == ".." or clean.startswith("../"):
        return True
    return any(clean.startswith(prefix) or clean == prefix.rstrip("/") for prefix in DENYLIST)


def _sha(value: str) -> str:
    """Input: a SHA or an image ("ghcr.io/x/kirana-backend:<sha>"). Output: the SHA."""
    return value.rsplit(":", 1)[-1].strip()


# --- get_commit -------------------------------------------------------------------------------


class GetCommitInput(BaseModel):
    sha: str = Field(
        description="A commit SHA, or an image reference ending in ':<sha>' (from get_workloads / get_changes)."
    )


def get_commit(ctx: ToolContext, args: GetCommitInput) -> ToolResult:
    """The commit behind a deploy: what changed in the code.

    Input:  ctx, args.sha (or an image reference).
    Output: ToolResult: message, author, date, changed files with their (cut) diffs.
    """
    sha = _sha(args.sha)
    commit = ctx.code.commit(sha)
    if commit is None:
        return ToolResult(tool="get_commit", summary=f"commit {sha} not found", data={})

    files = [f for f in commit.files if not _denied(f["filename"])]
    hidden = len(commit.files) - len(files)
    first_line = commit.message.splitlines()[0]
    return ToolResult(
        tool="get_commit",
        summary=f"{commit.sha[:12]} by {commit.author} at {hhmm(commit.date)}: '{first_line}', {len(files)} files",
        data={
            "sha": commit.sha,
            "message": commit.message,
            "author": commit.author,
            "date": hhmm(commit.date),
            "files": files,
        },
        notes=[f"{hidden} files not shown (not readable by the agent)"] if hidden else [],
    )


# --- get_ci_runs ------------------------------------------------------------------------------


class GetCiRunsInput(BaseModel):
    sha: str = Field(description="A commit SHA, or an image reference ending in ':<sha>'.")


def get_ci_runs(ctx: ToolContext, args: GetCiRunsInput) -> ToolResult:
    """How the commit was built: did CI pass, were tests skipped?

    Input:  ctx, args.sha.
    Output: ToolResult: each CI run (workflow, trigger, result, link) with its jobs' results.
    """
    runs = ctx.code.ci_runs(_sha(args.sha))
    if not runs:
        return ToolResult(
            tool="get_ci_runs", summary=f"no CI runs for {_sha(args.sha)[:12]}", data={"runs": []}
        )
    rows: list[dict[str, Any]] = [
        {
            "workflow": r.name,
            "trigger": r.event,
            "status": r.status,
            "result": r.conclusion,
            "created": hhmm(r.created),
            "url": r.url,
            "jobs": r.jobs,
        }
        for r in runs
    ]
    # Point out skipped jobs: an image built with its tests skipped is a strong clue.
    skipped = [
        f"{r['workflow']}: {j['name']}" for r in rows for j in r["jobs"] if j["conclusion"] == "skipped"
    ]
    summary = "; ".join(f"{r['workflow']} ({r['trigger']}) {r['result'] or r['status']}" for r in rows[:3])
    if skipped:
        summary += f"; skipped jobs: {', '.join(skipped)}"
    return ToolResult(tool="get_ci_runs", summary=summary, data={"runs": rows})


# --- search_code ------------------------------------------------------------------------------


class SearchCodeInput(BaseModel):
    query: str = Field(description="Text, or a file / class name from a stack trace, e.g. 'PackSize'.")
    ref: str | None = Field(
        None, description="A commit SHA or branch. Default: the main branch being deployed."
    )


def search_code(ctx: ToolContext, args: SearchCodeInput) -> ToolResult:
    """Find code: where a class, function or message is.

    Input:  ctx, args (query, ref).
    Output: ToolResult: matching file paths (and lines, when the source supports text search).
    """
    ref = args.ref or ctx.knowledge_ref
    matches = [m for m in ctx.code.search(args.query, ref, 20) if not _denied(m["path"])]
    if not matches:
        return ToolResult(
            tool="search_code", summary=f"no code found for '{args.query}'", data={"matches": []}
        )
    return ToolResult(
        tool="search_code",
        summary=f"{len(matches)} matches for '{args.query}', e.g. {matches[0]['path']}",
        data={"matches": matches, "ref": ref},
    )


# --- read_file --------------------------------------------------------------------------------


class ReadFileInput(BaseModel):
    path: str = Field(
        description="A repo path, e.g. 'backend/src/main/java/com/kirana/mapper/PackSize.java'."
    )
    ref: str | None = Field(
        None, description="A commit SHA or branch. Default: the main branch being deployed."
    )
    around_line: int | None = Field(
        None, ge=1, description="Show the lines around this line number (e.g. from a stack trace)."
    )


def read_file(ctx: ToolContext, args: ReadFileInput) -> ToolResult:
    """Read a source file (or the part around one line).

    Input:  ctx, args (path, ref, optional line).
    Output: ToolResult: numbered lines; the whole file if short, else 40 lines around around_line.
    """
    if _denied(args.path):
        return ToolResult.failed("read_file", f"{args.path} is not readable by the agent")
    ref = args.ref or ctx.knowledge_ref
    path = normalize_path(args.path)
    text = ctx.code.read_file(path, ref)
    if text is None:
        return ToolResult(tool="read_file", summary=f"{path} not found at {ref}", data={})

    lines = text.splitlines()
    notes: list[str] = []
    # A line number past the end (a stale stack trace?): show the end of the file and say so.
    if args.around_line and args.around_line > len(lines):
        notes.append(f"line {args.around_line} is past the end: the file has {len(lines)} lines")
        args = args.model_copy(update={"around_line": len(lines)})
    # Choose the slice to show: 20 lines either side of a given line, or the first 80 lines.
    if args.around_line:
        start, end = max(args.around_line - 20, 1), min(args.around_line + 20, len(lines))
    else:
        start, end = 1, min(80, len(lines))
    shown = [f"{n:>5}  {lines[n - 1]}" for n in range(start, end + 1)]

    if not (start == 1 and end == len(lines)):
        notes.append(f"showing lines {start}-{end} of {len(lines)}")
    return ToolResult(
        tool="read_file",
        summary=f"{path}@{ref[:12]}: {len(lines)} lines",
        data={"path": path, "ref": ref, "lines": shown},
        notes=notes,
    )
