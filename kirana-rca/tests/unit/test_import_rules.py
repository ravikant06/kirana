"""The layering rules of docs/PLAN.md, enforced.

The tools package is shared by the agent and the MCP server, so it must not depend on either's
framework. Checked by reading the source (ast), so it holds even for code that isn't imported yet.
"""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "kirana_rca"
FORBIDDEN_IN_TOOLS = {"langchain", "langchain_core", "langgraph", "mcp"}


def _imported_packages(path: Path) -> set[str]:
    tree = ast.parse(path.read_text())
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module.split(".")[0])
    return names


def test_tools_import_no_agent_or_mcp_framework() -> None:
    offenders = {
        str(p.relative_to(SRC)): sorted(_imported_packages(p) & FORBIDDEN_IN_TOOLS)
        for p in (SRC / "tools").rglob("*.py")
        if _imported_packages(p) & FORBIDDEN_IN_TOOLS
    }
    assert offenders == {}


def test_core_imports_no_other_kirana_rca_layer() -> None:
    for p in (SRC / "core").rglob("*.py"):
        tree = ast.parse(p.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("kirana_rca."):
                assert node.module.startswith("kirana_rca.core") or node.module == "kirana_rca", (
                    p,
                    node.module,
                )
