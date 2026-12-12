"""Against the running kind cluster and compose infrastructure (make test-integration).

These prove what unit tests can't: the agent's identity is really read-only, and every dependency
answers. Skipped in CI (no cluster there).
"""

import pytest

from kirana_rca.core.settings import Settings
from kirana_rca.health import _may, run_all
from kirana_rca.tools.sources.kubernetes import kube_api_client

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def settings() -> Settings:
    return Settings()  # reads kirana-rca/.env


@pytest.mark.parametrize(
    ("verb", "group", "resource", "subresource", "allowed"),
    [
        ("list", "", "pods", "", True),
        ("get", "apps", "deployments", "", True),
        ("list", "batch", "jobs", "", True),
        ("create", "", "pods", "", False),
        ("delete", "", "pods", "", False),
        ("patch", "apps", "deployments", "", False),
        ("update", "apps", "deployments", "scale", False),
        ("get", "", "secrets", "", False),
        ("list", "", "secrets", "", False),
        ("create", "", "pods", "exec", False),
        ("get", "", "pods", "log", False),
    ],
)
def test_the_agent_identity_is_read_only(
    settings: Settings, verb: str, group: str, resource: str, subresource: str, allowed: bool
) -> None:
    assert _may(kube_api_client(settings), verb, resource, subresource, group) is allowed


def test_every_dependency_check_passes(settings: Settings) -> None:
    failed = [f"{r.name}: {r.detail}" for r in run_all(settings) if not r.ok]
    assert failed == []
