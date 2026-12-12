"""KnowledgeSource: the service catalog and the runbooks.

Two implementations of the same interface:
- FileKnowledgeSource:   reads the repo checkout (on the Mac, where the repo is).
- GitHubKnowledgeSource: reads the same files from GitHub at a ref (in a pod, no checkout).
On GKE these files could equally come from Backstage or Confluence: one more adapter.
"""

from pathlib import Path
from typing import Any

import yaml

from kirana_rca.tools.sources.base import CodeSource

CATALOG_PATH = "docs/service-catalog.yaml"
RUNBOOK_DIR = "docs/runbooks"


def _safe_name(alert_name: str) -> str:
    """Input: an alert name. Output: the same name if it is a plain word, else ValueError.

    Stops a crafted name ("../../etc/passwd") from reading other files.
    """
    if not alert_name.replace("_", "").isalnum():
        raise ValueError(f"not an alert name: {alert_name!r}")
    return alert_name


class FileKnowledgeSource:
    """Catalog and runbooks from a local checkout of the repository."""

    def __init__(self, repo_root: str) -> None:
        self.root = Path(repo_root)

    def catalog(self) -> dict[str, Any]:
        """Input: none. Output: the catalog as a dict."""
        data: dict[str, Any] = yaml.safe_load((self.root / CATALOG_PATH).read_text())
        return data

    def runbook(self, alert_name: str) -> str | None:
        """Input: an alert name. Output: its runbook's Markdown, or None."""
        path = self.root / RUNBOOK_DIR / f"{_safe_name(alert_name)}.md"
        return path.read_text() if path.exists() else None


class GitHubKnowledgeSource:
    """Catalog and runbooks from GitHub at a fixed ref (a branch)."""

    def __init__(self, code: CodeSource, ref: str) -> None:
        self.code = code
        self.ref = ref

    def catalog(self) -> dict[str, Any]:
        """Input: none. Output: the catalog as a dict (raises FileNotFoundError if missing)."""
        text = self.code.read_file(CATALOG_PATH, self.ref)
        if text is None:
            raise FileNotFoundError(f"{CATALOG_PATH} not found at {self.ref}")
        data: dict[str, Any] = yaml.safe_load(text)
        return data

    def runbook(self, alert_name: str) -> str | None:
        """Input: an alert name. Output: its runbook's Markdown, or None."""
        return self.code.read_file(f"{RUNBOOK_DIR}/{_safe_name(alert_name)}.md", self.ref)
