"""CodeSource backed by the GitHub REST API: commits, diffs, CI runs, files, search.

Works without a token for a public repository (60 requests an hour). GitHub's code search needs a
token; without one, `search` matches file paths only (one call to the repository's file tree).
Results are cached per process: a commit or a file at a SHA never changes.
"""

import logging
from datetime import datetime
from typing import Any

import httpx

from kirana_rca.tools.sources.base import CiRun, Commit
from kirana_rca.tools.sources.http import SourceError, get_json

log = logging.getLogger(__name__)

# A diff longer than this (characters, per file) is cut: the model needs the shape, not every line.
_MAX_PATCH_CHARS = 3000


class GitHubCodeSource:
    """CodeSource for one GitHub repository."""

    def __init__(
        self, repo: str, token: str | None, timeout: float, transport: httpx.BaseTransport | None = None
    ) -> None:
        """Input: repo ("owner/name"), optional token, timeout in seconds, optional transport (tests).
        Output: a ready source."""
        self.repo = repo
        self.has_token = bool(token)
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self.http = httpx.Client(
            base_url="https://api.github.com", headers=headers, timeout=timeout, transport=transport
        )
        # Caches: a commit, or the file tree at a SHA, never changes, so ask GitHub only once.
        self._commits: dict[str, Commit | None] = {}
        self._trees: dict[str, list[str]] = {}
        self._runs: dict[str, list[CiRun]] = {}

    def commit(self, sha: str) -> Commit | None:
        """Input: a commit SHA. Output: the commit with its files and (cut) diffs, or None."""
        if sha not in self._commits:
            self._commits[sha] = self._fetch_commit(sha)
        return self._commits[sha]

    def _fetch_commit(self, sha: str) -> Commit | None:
        """Input: a commit SHA. Output: the commit from GitHub, or None when GitHub doesn't know it."""
        try:
            body = get_json(self.http, f"/repos/{self.repo}/commits/{sha}", source="github")
        except SourceError as e:
            if " 404" in str(e) or " 422" in str(e):  # unknown SHA
                return None
            raise
        files = [
            {
                "filename": f["filename"],
                "status": f["status"],
                "additions": f["additions"],
                "deletions": f["deletions"],
                "patch": (f.get("patch") or "")[:_MAX_PATCH_CHARS],
            }
            for f in body.get("files", [])
        ]
        return Commit(
            sha=body["sha"],
            message=body["commit"]["message"],
            author=body["commit"]["author"]["name"],
            date=datetime.fromisoformat(body["commit"]["author"]["date"].replace("Z", "+00:00")),
            files=files,
        )

    def ci_runs(self, sha: str) -> list[CiRun]:
        """Input: a commit SHA (full or short). Output: its workflow runs with their jobs, newest first."""
        # GitHub filters runs by the FULL SHA: resolve a short one through the commit first.
        commit = self.commit(sha)
        if commit is None:
            return []
        if commit.sha in self._runs:  # cached: without a token GitHub allows only 60 calls an hour
            return self._runs[commit.sha]
        body = get_json(self.http, f"/repos/{self.repo}/actions/runs", {"head_sha": commit.sha}, "github")
        runs = []
        # At most 3 runs: each costs one more call for its jobs (1 + 1 + 3 calls in total).
        for r in body.get("workflow_runs", [])[:3]:
            # The jobs of a run show what really happened, e.g. a "test" job that was skipped.
            jobs_body = get_json(self.http, r["jobs_url"], source="github")
            jobs = [
                {"name": j["name"], "conclusion": j.get("conclusion") or ""}
                for j in jobs_body.get("jobs", [])
            ]
            runs.append(
                CiRun(
                    name=r["name"],
                    event=r["event"],
                    status=r["status"],
                    conclusion=r.get("conclusion") or "",
                    created=datetime.fromisoformat(r["created_at"].replace("Z", "+00:00")),
                    url=r["html_url"],
                    jobs=jobs,
                )
            )
        self._runs[commit.sha] = runs
        return runs

    def read_file(self, path: str, ref: str) -> str | None:
        """Input: a repo path, a ref (SHA or branch). Output: the file's text, or None if absent."""
        response = self.http.get(
            f"/repos/{self.repo}/contents/{path}",
            params={"ref": ref},
            headers={"Accept": "application/vnd.github.raw"},  # the raw file, not base64 JSON
        )
        if response.status_code == 404:
            return None
        if response.status_code >= 400:
            raise SourceError(f"github answered {response.status_code} for {path}@{ref}")
        return response.text

    def search(self, query: str, ref: str, limit: int) -> list[dict[str, Any]]:
        """Find code.

        Input:  query (text, or a file / class name), ref (used for path search), limit.
        Output: matches, each {"path": ...}. With a token: GitHub code search (default branch).
                Without: paths containing the query (case-insensitive), from the file tree at ref.
        """
        if self.has_token:
            body = get_json(
                self.http, "/search/code", {"q": f"{query} repo:{self.repo}", "per_page": limit}, "github"
            )
            return [{"path": item["path"]} for item in body.get("items", [])][:limit]

        # No token: match file paths. Enough for "PackSize" → .../PackSize.java.
        needle = query.lower()
        paths = [p for p in self._tree(ref) if needle in p.lower()]
        return [{"path": p} for p in paths[:limit]]

    def _tree(self, ref: str) -> list[str]:
        """Input: a ref. Output: every file path in the repository at that ref (cached; one API call)."""
        if ref not in self._trees:
            body = get_json(self.http, f"/repos/{self.repo}/git/trees/{ref}", {"recursive": "1"}, "github")
            self._trees[ref] = [item["path"] for item in body.get("tree", []) if item.get("type") == "blob"]
        return self._trees[ref]
