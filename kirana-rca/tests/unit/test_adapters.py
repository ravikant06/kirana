"""The local adapters, offline: recorded HTTP responses instead of the real services.

The live integration tests prove the adapters work against the cluster; these prove their
parsing in CI, where there is no cluster (a format change shows up here first).
"""

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from kirana_rca.tools.sources.github import GitHubCodeSource
from kirana_rca.tools.sources.http import SourceError
from kirana_rca.tools.sources.knowledge import GitHubKnowledgeSource
from kirana_rca.tools.sources.observability import LokiLogSource, PrometheusMetricSource, TempoTraceSource
from tests.unit.fakes import FakeCode

T0 = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)
T1 = datetime(2026, 12, 13, 10, 0, tzinfo=UTC)


def transport(routes: dict[str, Any], calls: list[str] | None = None) -> httpx.MockTransport:
    """A fake HTTP server.

    Input:  routes: URL path -> JSON body (or an int status code), calls: a list to record paths in.
    Output: a transport that answers from `routes` (404 for anything else).
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(request.url.path)
        answer = routes.get(request.url.path)
        if answer is None:
            return httpx.Response(404, text="not found")
        if isinstance(answer, int):
            return httpx.Response(answer, text="boom")
        return httpx.Response(200, json=answer)

    return httpx.MockTransport(handler)


# --- Loki -------------------------------------------------------------------------------------


def test_loki_flattens_streams_newest_first() -> None:
    body = {
        "data": {
            "result": [
                {"stream": {"pod": "a"}, "values": [["1765616400000000000", "older"]]},
                {"stream": {"pod": "b"}, "values": [["1765620000000000000", "newer"]]},
            ]
        }
    }
    source = LokiLogSource("http://loki", None, 5, transport({"/loki/api/v1/query_range": body}))
    lines = source.query('{app="x"}', T0, T1, 10)
    assert [line.line for line in lines] == ["newer", "older"]
    assert lines[0].labels == {"pod": "b"}


# --- Prometheus -------------------------------------------------------------------------------


def test_prometheus_parses_series_and_active_alerts() -> None:
    routes = {
        "/api/v1/query_range": {
            "data": {
                "result": [
                    {
                        "metric": {"consumergroup": "kirana-fulfilment"},
                        "values": [[1765616400, "3"], [1765616460, "NaN"]],
                    }
                ]
            }
        },
        "/api/v1/rules": {
            "data": {
                "groups": [
                    {
                        "rules": [
                            {
                                "name": "OutboxBacklogStuck",
                                "alerts": [
                                    {
                                        "state": "firing",
                                        "labels": {"service": "backend-worker"},
                                        "annotations": {"runbook": "docs/runbooks/OutboxBacklogStuck.md"},
                                        "activeAt": "2026-12-13T09:58:01.123456789Z",
                                        "value": "1.13e+02",
                                    }
                                ],
                            },
                            {"name": "Quiet", "alerts": []},
                        ]
                    }
                ]
            }
        },
    }
    source = PrometheusMetricSource("http://prom", None, 5, transport(routes))

    series = source.query_range("lag", T0, T1, 60)
    assert series[0].labels == {"consumergroup": "kirana-fulfilment"} and series[0].points[0][1] == 3.0

    alerts = source.alerts()
    assert [a.name for a in alerts] == ["OutboxBacklogStuck"]  # the quiet rule has no alert
    assert alerts[0].annotations["runbook"] == "docs/runbooks/OutboxBacklogStuck.md"
    assert (
        alerts[0].active_since is not None and alerts[0].active_since.minute == 58
    )  # 9-digit fraction parsed


# --- Tempo ------------------------------------------------------------------------------------


def test_tempo_parses_a_trace_and_a_missing_trace_is_empty() -> None:
    otlp = {
        "trace": {
            "resourceSpans": [
                {
                    "resource": {
                        "attributes": [
                            {"key": "service.name", "value": {"stringValue": "kirana-backend"}},
                            {"key": "k8s.pod.name", "value": {"stringValue": "backend-web-a"}},
                        ]
                    },
                    "scopeSpans": [
                        {
                            "spans": [
                                {
                                    "spanId": "AAA=",
                                    "name": "http post /orders",
                                    "startTimeUnixNano": "1765616400000000000",
                                    "endTimeUnixNano": "1765616401580000000",
                                    "status": {},
                                },
                                {
                                    "spanId": "BBB=",
                                    "parentSpanId": "AAA=",
                                    "name": "HTTP POST payment-mock.external",
                                    "startTimeUnixNano": "1765616400010000000",
                                    "endTimeUnixNano": "1765616401528000000",
                                    "status": {"code": "STATUS_CODE_ERROR"},
                                    "attributes": [{"key": "status", "value": {"stringValue": "503"}}],
                                },
                            ]
                        }
                    ],
                }
            ]
        }
    }
    source = TempoTraceSource("http://tempo", None, 5, transport({"/api/v2/traces/abc": otlp}))

    spans = source.get_trace("abc")
    child = next(s for s in spans if s.parent_id == "AAA=")
    assert (
        child.error
        and child.attributes["status"] == "503"
        and child.attributes["k8s.pod.name"] == "backend-web-a"
    )
    assert round(child.duration_ms) == 1518
    assert source.get_trace("missing") == []  # 404 = not found, not an error


def test_tempo_errors_become_source_errors() -> None:
    """Review issue 4: a Tempo failure must be a SourceError (a readable failed result), not a crash."""
    source = TempoTraceSource("http://tempo", None, 5, transport({"/api/v2/traces/abc": 500}))
    with pytest.raises(SourceError, match="tempo answered 500"):
        source.get_trace("abc")


# --- GitHub -----------------------------------------------------------------------------------


def _commit_body(sha: str) -> dict[str, Any]:
    return {
        "sha": sha,
        "commit": {
            "message": "Orders: latest refund",
            "author": {"name": "dev", "date": "2026-12-13T09:00:00Z"},
        },
        "files": [
            {
                "filename": "backend/OrderMapper.java",
                "status": "modified",
                "additions": 7,
                "deletions": 1,
                "patch": "+" * 9000,
            }
        ],
    }


def test_github_commit_cuts_long_diffs_and_unknown_sha_is_none() -> None:
    source = GitHubCodeSource(
        "o/r", None, 5, transport({"/repos/o/r/commits/abc": _commit_body("abc" + "0" * 37)})
    )
    commit = source.commit("abc")
    assert commit is not None and len(commit.files[0]["patch"]) == 3000
    assert source.commit("nope") is None


def test_github_ci_runs_reads_at_most_three_runs_and_caches() -> None:
    """Review issue 11: at most 1 + 1 + 3 calls, and none the second time."""
    sha = "abc" + "0" * 37
    runs = [
        {
            "name": f"run{i}",
            "event": "push",
            "status": "completed",
            "conclusion": "success",
            "created_at": "2026-12-13T09:00:00Z",
            "html_url": "u",
            "jobs_url": f"https://api.github.com/jobs/{i}",
        }
        for i in range(6)
    ]
    routes: dict[str, Any] = {
        "/repos/o/r/commits/abc": _commit_body(sha),
        "/repos/o/r/actions/runs": {"workflow_runs": runs},
    }
    routes.update({f"/jobs/{i}": {"jobs": [{"name": "test", "conclusion": "skipped"}]} for i in range(6)})
    calls: list[str] = []
    source = GitHubCodeSource("o/r", None, 5, transport(routes, calls))

    first = source.ci_runs("abc")
    assert len(first) == 3 and first[0].jobs == [{"name": "test", "conclusion": "skipped"}]
    assert len(calls) == 5  # commit + runs + 3 jobs
    source.ci_runs("abc")
    assert len(calls) == 5  # cached


def test_github_search_without_token_matches_file_paths() -> None:
    tree = {
        "tree": [
            {"path": "backend/src/main/java/com/kirana/mapper/PackSize.java", "type": "blob"},
            {"path": "backend/src", "type": "tree"},
        ]
    }
    source = GitHubCodeSource("o/r", None, 5, transport({"/repos/o/r/git/trees/main": tree}))
    assert source.search("packsize", "main", 10) == [
        {"path": "backend/src/main/java/com/kirana/mapper/PackSize.java"}
    ]


# --- knowledge from GitHub (what pods use) ----------------------------------------------------


def test_github_knowledge_reads_catalog_and_runbooks_at_the_ref() -> None:
    code = FakeCode(
        files={
            "docs/service-catalog.yaml": "services:\n  backend-web:\n    kind: deployment\n",
            "docs/runbooks/OutboxBacklogStuck.md": "# OutboxBacklogStuck\n",
        }
    )
    knowledge = GitHubKnowledgeSource(code, "stage-10-docker")
    assert knowledge.catalog()["services"]["backend-web"]["kind"] == "deployment"
    assert knowledge.runbook("OutboxBacklogStuck") == "# OutboxBacklogStuck\n"
    assert knowledge.runbook("Missing") is None
    with pytest.raises(ValueError):
        knowledge.runbook("../../etc/passwd")  # only plain alert names
