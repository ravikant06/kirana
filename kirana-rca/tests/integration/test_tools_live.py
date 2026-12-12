"""Every tool against the running cluster (make test-integration): real adapters, real data.

The unit tests prove each tool's logic with fakes; this proves the adapters speak to Loki,
Prometheus, Tempo, Kubernetes and GitHub correctly. Answers vary with the cluster's state, so
these check that each tool answers without an error, not what it says.
"""

import pytest

from kirana_rca.core.settings import Settings
from kirana_rca.tools.context import ToolContext, build_context
from kirana_rca.tools.registry import BY_NAME
from kirana_rca.tools.runner import run_tool

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def ctx() -> ToolContext:
    return build_context(Settings())  # kirana-rca/.env


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("list_alerts", {}),
        ("get_service", {"name": "backend-worker"}),
        ("get_runbook", {"alert_name": "OutboxBacklogStuck"}),
        ("query_metrics", {"promql": "sum by (consumergroup) (kafka_consumergroup_lag)", "minutes_back": 30}),
        ("search_logs", {"service": "backend-web", "minutes_back": 30}),
        ("get_events", {"minutes_back": 1440}),
        ("search_traces", {"service": "backend-web", "minutes_back": 30}),
        ("get_workloads", {}),
        ("get_workloads", {"service": "backend-web"}),
        ("get_changes", {"minutes_back": 1440}),
        ("get_resource", {"kind": "ConfigMap", "name": "backend-config"}),
        ("search_code", {"query": "PackSize"}),
        ("read_file", {"path": "backend/src/main/java/com/kirana/mapper/PackSize.java"}),
        ("resolve_reference", {"kind": "order_id", "value": "1"}),
    ],
)
def test_tool_answers_against_the_cluster(ctx: ToolContext, tool: str, args: dict[str, object]) -> None:
    result = run_tool(BY_NAME[tool], ctx, args)
    assert result.error is None, result.summary
    assert result.summary


def test_commit_and_ci_of_the_deployed_backend(ctx: ToolContext) -> None:
    image = run_tool(BY_NAME["get_workloads"], ctx, {"service": "backend-web"}).data["deployment"]["images"][
        0
    ]
    assert run_tool(BY_NAME["get_commit"], ctx, {"sha": image}).error is None
    assert run_tool(BY_NAME["get_ci_runs"], ctx, {"sha": image}).error is None


def test_a_real_trace_opens_as_a_tree(ctx: ToolContext) -> None:
    found = run_tool(BY_NAME["search_traces"], ctx, {"service": "backend-web", "minutes_back": 30})
    trace_id = found.data["traces"][0]["trace_id"]
    tree = run_tool(BY_NAME["get_trace"], ctx, {"trace_id": trace_id})
    assert tree.error is None and tree.data["tree"]
