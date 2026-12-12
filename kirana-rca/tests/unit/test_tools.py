"""Each tool with fake sources: the right query, a useful summary, grouped and structured output."""

import json

from kirana_rca.tools.registry import BY_NAME
from kirana_rca.tools.runner import run_tool
from kirana_rca.tools.sources.base import Alert, CiRun, Commit, LogLine, Series, Span, TraceSummary
from tests.unit.fakes import (
    NOW,
    FakeCluster,
    FakeCode,
    FakeKnowledge,
    FakeLogs,
    FakeMetrics,
    FakeTraces,
    at,
    make_context,
)


def ecs(message: str, level: str = "WARN", **extra: object) -> str:
    """Input: a message. Output: a backend-style ECS JSON log line."""
    return json.dumps({"log": {"level": level}, "message": message, **extra})


# --- alerts, catalog, runbooks ----------------------------------------------------------------


def test_list_alerts_puts_firing_first_and_keeps_the_runbook() -> None:
    alerts = [
        Alert("KafkaConsumerLagHigh", "pending", {"service": "kafka"}, {}, at(2), "30"),
        Alert(
            "OutboxBacklogStuck",
            "firing",
            {"service": "backend-worker", "severity": "page"},
            {"summary": "events stuck", "runbook": "docs/runbooks/OutboxBacklogStuck.md"},
            at(10),
            "214",
        ),
    ]
    r = run_tool(BY_NAME["list_alerts"], make_context(metrics=FakeMetrics(alerts=alerts)), {})
    assert r.data["alerts"][0]["name"] == "OutboxBacklogStuck"
    assert r.data["alerts"][0]["runbook"] == "docs/runbooks/OutboxBacklogStuck.md"
    assert r.summary.startswith("1 firing, 1 pending")


def test_get_service_shows_dependencies_and_who_depends_on_it() -> None:
    r = run_tool(BY_NAME["get_service"], make_context(), {"name": "postgres"})
    assert r.data["kind"] == "external-infra"
    assert sorted(r.data["used_by"]) == ["backend-web", "backend-worker"]


def test_an_unknown_service_suggests_the_nearest_names() -> None:
    r = run_tool(BY_NAME["get_service"], make_context(), {"name": "backend-wrker"})
    assert r.error and "did you mean backend-worker" in r.error


def test_get_runbook_returns_the_markdown_or_says_there_is_none() -> None:
    ctx = make_context(
        knowledge=FakeKnowledge(runbooks={"OutboxBacklogStuck": "# X\n**Means:** events wait\n"})
    )
    assert (
        "events wait" in run_tool(BY_NAME["get_runbook"], ctx, {"alert_name": "OutboxBacklogStuck"}).summary
    )
    assert run_tool(BY_NAME["get_runbook"], ctx, {"alert_name": "Nope"}).summary == "no runbook for Nope"


# --- logs and events --------------------------------------------------------------------------


def test_search_logs_uses_the_catalog_selector_and_groups_by_message() -> None:
    lines = [
        LogLine(
            at(i),
            {"level": "WARN", "pod": "backend-web-a"},
            ecs(f"Order {1000 + i} placed, but payment unavailable"),
        )
        for i in range(5)
    ]
    lines.append(
        LogLine(at(3), {"level": "ERROR", "pod": "backend-web-b"}, ecs("Redis command timed out", "ERROR"))
    )
    logs = FakeLogs(lines)

    r = run_tool(
        BY_NAME["search_logs"],
        make_context(logs=logs),
        {"service": "backend-web", "level": "warn", "contains": "pay"},
    )

    assert (
        logs.queries[0]
        == '{namespace="kirana", app="backend", component="web", level=~"ERROR|WARN|WARNING"} |= "pay"'
    )
    groups = r.data["groups"]
    assert groups[0]["count"] == 5 and groups[0]["pattern"] == "Order <n> placed, but payment unavailable"
    assert r.summary.startswith("6 lines in 2 message groups")


def test_search_logs_brings_the_exception_and_where_it_was_thrown() -> None:
    line = ecs(
        "Unhandled exception",
        "ERROR",
        error={
            "type": "NumberFormatException",
            "message": 'For input string: "1.5"',
            "stack_trace": "java.lang.NumberFormatException\n\tat com.kirana.mapper.PackSize.unitPrice(PackSize.java:24)\n\tat x",
        },
    )
    r = run_tool(
        BY_NAME["search_logs"], make_context(logs=FakeLogs([LogLine(at(1), {"level": "ERROR"}, line)])), {}
    )
    example = r.data["groups"][0]["example"]
    assert "NumberFormatException" in example and "PackSize.java:24" in example


def test_get_events_groups_and_reads_oldest_first() -> None:
    def ev(reason: str, name: str, msg: str, kind: str = "Deployment", type_: str = "Normal") -> str:
        return json.dumps({"reason": reason, "name": name, "msg": msg, "kind": kind, "type": type_})

    lines = [
        LogLine(
            at(1),
            {"namespace": "kirana"},
            ev("BackOff", "backend-worker-x", "Back-off restarting", "Pod", "Warning"),
        ),
        LogLine(
            at(2),
            {"namespace": "kirana"},
            ev("BackOff", "backend-worker-x", "Back-off restarting", "Pod", "Warning"),
        ),
        LogLine(
            at(9),
            {"namespace": "kirana"},
            ev("ScalingReplicaSet", "backend-worker", "Scaled down replica set backend-worker-1 from 1 to 0"),
        ),
    ]
    r = run_tool(BY_NAME["get_events"], make_context(logs=FakeLogs(lines)), {})
    events = r.data["events"]
    assert [e["reason"] for e in events] == ["ScalingReplicaSet", "BackOff"]
    assert events[1]["count"] == 2
    assert "1 warnings" in r.summary


# --- metrics and traces -----------------------------------------------------------------------


def test_query_metrics_summarizes_each_series() -> None:
    series = [
        Series({"consumergroup": "kirana-fulfilment"}, [(at(30 - i), float(i * 10)) for i in range(30)])
    ]
    r = run_tool(
        BY_NAME["query_metrics"],
        make_context(metrics=FakeMetrics(series)),
        {"promql": "lag", "threshold": 50},
    )
    row = r.data["series"][0]
    assert (row["first"], row["last"], row["max"], row["trend"]) == (0.0, 290.0, 290.0, "up")
    assert row["first_above_threshold"] != "never"


def test_search_traces_builds_traceql_from_the_fields() -> None:
    traces = FakeTraces(found=[TraceSummary("a" * 32, "kirana-backend", "http post /orders", at(1), 1580)])
    r = run_tool(
        BY_NAME["search_traces"],
        make_context(traces=traces),
        {"service": "backend-web", "errors_only": True, "min_duration_ms": 500},
    )
    assert (
        traces.queries[0]
        == '{ resource.k8s.deployment.name = "backend-web" && (status = error || span.status =~ "5..") && duration > 500ms }'
    )
    assert "1580 ms" in r.summary


def test_get_trace_draws_the_tree_and_names_the_slowest_span() -> None:
    spans = [
        Span("1", "", "kirana-backend", "http post /orders", at(1), 1580, False),
        Span(
            "2",
            "1",
            "kirana-backend",
            "HTTP POST payment-mock.external",
            at(1),
            1518,
            True,
            {"k8s.pod.name": "backend-web-a"},
        ),
        Span("3", "1", "kirana-backend", "query", at(1), 1.5, False),
    ]
    r = run_tool(BY_NAME["get_trace"], make_context(traces=FakeTraces(spans=spans)), {"trace_id": "b" * 32})
    assert r.data["error_spans"] == ["kirana-backend: HTTP POST payment-mock.external"]
    assert r.data["slowest_span"].startswith("HTTP POST payment-mock.external")
    assert any("  HTTP POST payment-mock.external  [backend-web-a]  ERROR" in line for line in r.data["tree"])


# --- kubernetes -------------------------------------------------------------------------------


def _deployment(
    name: str, wanted: int, ready: int, image: str = "img:1", cause: str = ""
) -> dict[str, object]:
    return {
        "metadata": {
            "name": name,
            "namespace": "kirana",
            "annotations": {"kubernetes.io/change-cause": cause, "deployment.kubernetes.io/revision": "7"},
        },
        "spec": {
            "replicas": wanted,
            "selector": {"matchLabels": {"app": "backend"}},
            "template": {
                "spec": {
                    "containers": [
                        {"name": "backend", "image": image, "resources": {"limits": {"memory": "450Mi"}}}
                    ]
                }
            },
        },
        "status": {"readyReplicas": ready, "updatedReplicas": ready, "conditions": []},
    }


def test_get_workloads_shows_why_pods_are_not_ready() -> None:
    pod = {
        "metadata": {"name": "backend-web-x", "namespace": "kirana"},
        "spec": {"nodeName": "kirana-worker"},
        "status": {
            "phase": "Running",
            "containerStatuses": [
                {
                    "ready": False,
                    "restartCount": 4,
                    "state": {"waiting": {"reason": "CrashLoopBackOff"}},
                    "lastState": {
                        "terminated": {
                            "reason": "OOMKilled",
                            "exitCode": 137,
                            "finishedAt": "2026-12-13T09:58:00Z",
                        }
                    },
                }
            ],
        },
    }
    cluster = FakeCluster(
        {"Deployment": [_deployment("backend-web", 2, 1, cause="cost: right-size")], "Pod": [pod]}
    )
    r = run_tool(BY_NAME["get_workloads"], make_context(cluster=cluster), {"service": "backend-web"})
    assert r.data["pods"][0]["waiting"] == "CrashLoopBackOff"
    assert r.data["pods"][0]["last_exit"].startswith("OOMKilled (exit 137)")
    assert r.data["deployment"]["change_cause"] == "cost: right-size"
    assert "1 of 1 pods not ready" in r.summary


def test_get_workloads_says_when_a_service_lives_outside_the_cluster() -> None:
    r = run_tool(BY_NAME["get_workloads"], make_context(), {"service": "postgres"})
    assert r.error is None and "no Kubernetes workload" in r.summary


def test_get_workloads_overview_lists_unhealthy_first() -> None:
    cluster = FakeCluster(
        {"Deployment": [_deployment("frontend", 2, 2), _deployment("backend-worker", 1, 0)]}
    )
    r = run_tool(BY_NAME["get_workloads"], make_context(cluster=cluster), {})
    assert r.data["deployments"][0]["name"] == "kirana/backend-worker"
    assert "1 not healthy" in r.summary


def test_get_changes_builds_a_timeline_of_rollouts_jobs_and_scaling() -> None:
    rs = {
        "metadata": {
            "name": "backend-web-9",
            "namespace": "kirana",
            "creationTimestamp": "2026-12-13T09:50:00Z",
            "ownerReferences": [{"kind": "Deployment", "name": "backend-web"}],
            "annotations": {
                "deployment.kubernetes.io/revision": "31",
                "kubernetes.io/change-cause": "deploy 30b4600",
            },
        },
        "spec": {"template": {"spec": {"containers": [{"image": "ghcr.io/x/kirana-backend:30b4600"}]}}},
    }
    old_rs = {
        **rs,
        "metadata": {**rs["metadata"], "creationTimestamp": "2026-12-10T09:50:00Z"},
    }  # outside the window
    job = {
        "metadata": {
            "name": "sales-report",
            "namespace": "kirana",
            "creationTimestamp": "2026-12-13T09:40:00Z",
        },
        "status": {"active": 1},
    }
    scaling = LogLine(
        at(5),
        {"namespace": "kirana"},
        json.dumps({"name": "backend-worker", "msg": "Scaled down replica set x from 1 to 0"}),
    )

    ctx = make_context(
        cluster=FakeCluster({"ReplicaSet": [rs, old_rs], "Job": [job]}), logs=FakeLogs([scaling])
    )
    r = run_tool(BY_NAME["get_changes"], ctx, {})
    kinds = [c["kind"] for c in r.data["changes"]]
    assert kinds == ["job", "rollout", "scaling"]  # oldest first; the old ReplicaSet is not listed
    assert r.data["changes"][1]["change_cause"] == "deploy 30b4600"


def test_get_resource_removes_bookkeeping_and_never_reads_secrets() -> None:
    cm = {
        "metadata": {
            "name": "backend-config",
            "namespace": "kirana",
            "managedFields": [{"x": 1}],
            "uid": "u",
            "annotations": {"kubectl.kubernetes.io/last-applied-configuration": "{...}"},
        },
        "data": {"DB_HOST": "postgres", "DB_PASSWORD": "pw"},
    }
    ctx = make_context(cluster=FakeCluster({"ConfigMap": [cm]}))
    r = run_tool(BY_NAME["get_resource"], ctx, {"kind": "ConfigMap", "name": "backend-config"})
    meta = r.data["object"]["metadata"]
    assert "managedFields" not in meta and "uid" not in meta and not meta["annotations"]
    assert r.data["object"]["data"]["DB_HOST"] == "postgres"

    refused = run_tool(BY_NAME["get_resource"], ctx, {"kind": "Secret", "name": "backend-jwt"})
    assert refused.error and "unsupported kind 'Secret'" in refused.error


# --- code and CI ------------------------------------------------------------------------------


def test_get_commit_accepts_an_image_reference_and_hides_answer_paths() -> None:
    commit = Commit(
        "30b4600" + "0" * 33,
        "Orders: show the latest refund's status\n\nbody",
        "dev",
        NOW,
        [
            {
                "filename": "backend/src/OrderMapper.java",
                "status": "modified",
                "additions": 7,
                "deletions": 1,
                "patch": "+x",
            },
            {
                "filename": "infra/k8s/incidents/bad-deploy/ground-truth.yaml",
                "status": "added",
                "additions": 1,
                "deletions": 0,
                "patch": "",
            },
        ],
    )
    r = run_tool(
        BY_NAME["get_commit"],
        make_context(code=FakeCode(commit=commit)),
        {"sha": "ghcr.io/x/kirana-backend:30b4600"},
    )
    assert [f["filename"] for f in r.data["files"]] == ["backend/src/OrderMapper.java"]
    assert "'Orders: show the latest refund's status'" in r.summary


def test_get_ci_runs_points_out_skipped_jobs() -> None:
    run = CiRun(
        "backend",
        "workflow_dispatch",
        "completed",
        "success",
        NOW,
        "u",
        [{"name": "test", "conclusion": "skipped"}, {"name": "image", "conclusion": "success"}],
    )
    r = run_tool(BY_NAME["get_ci_runs"], make_context(code=FakeCode(runs=[run])), {"sha": "abc"})
    assert "skipped jobs: backend: test" in r.summary


def test_read_file_shows_numbered_lines_around_a_line() -> None:
    text = "\n".join(f"line {n}" for n in range(1, 101))
    ctx = make_context(code=FakeCode(files={"a/B.java": text}))
    r = run_tool(BY_NAME["read_file"], ctx, {"path": "a/B.java", "around_line": 50})
    assert r.data["lines"][0].strip().startswith("30") and r.data["lines"][-1].strip().startswith("70")
    assert r.notes == ["showing lines 30-70 of 100"]


# --- references -------------------------------------------------------------------------------


def test_resolve_reference_finds_an_orders_services_and_traces() -> None:
    lines = [
        LogLine(
            at(2),
            {"app": "backend", "component": "worker", "trace_id": "t1"},
            ecs("OrderPaid for order 13704 -> warehouse unavailable"),
        ),
        LogLine(at(5), {"app": "backend", "component": "web", "trace_id": "t1"}, ecs("Order 13704 paid")),
    ]
    logs = FakeLogs(lines)
    r = run_tool(
        BY_NAME["resolve_reference"],
        make_context(logs=logs),
        {"kind": "url", "value": "http://localhost/orders/13704"},
    )
    assert '| order_id="13704"' in logs.queries[0]
    assert r.data["services"] == ["backend/web", "backend/worker"] and r.data["trace_ids"] == ["t1"]
    assert r.data["messages"][0]["message"] == "Order 13704 paid"  # oldest first


def test_get_workloads_overview_calls_out_a_deployment_scaled_to_zero() -> None:
    """Wanted 0 / ready 0 looks healthy but means not running at all (found in the worker-at-zero drill)."""
    cluster = FakeCluster(
        {"Deployment": [_deployment("frontend", 2, 2), _deployment("backend-worker", 0, 0)]}
    )
    r = run_tool(BY_NAME["get_workloads"], make_context(cluster=cluster), {})
    assert r.data["deployments"][0]["name"] == "kirana/backend-worker"
    assert "scaled to 0 (not running at all): kirana/backend-worker" in r.summary
