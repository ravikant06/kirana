"""Regression tests for the issues found in the R1.1 code review (one test per issue).

Each test failed before its fix: they keep the fixes from quietly coming undone.
"""

import json
from datetime import timedelta

import pytest

from kirana_rca.tools.common import WindowArgs, window
from kirana_rca.tools.models import ToolResult
from kirana_rca.tools.registry import BY_NAME
from kirana_rca.tools.runner import ToolSpec, fit, run_tool
from kirana_rca.tools.sources.base import LogLine, Series
from tests.unit.fakes import NOW, FakeCluster, FakeCode, FakeLogs, FakeMetrics, FakeTraces, at, make_context

# 1. The size cap must hold even for big NESTED data (it only shrank top-level lists before).


def test_fit_never_exceeds_the_limit_even_for_nested_data() -> None:
    node = {"object": {"status": {"images": [{"names": ["x" * 200]} for _ in range(300)]}}}
    small = fit(ToolResult(tool="get_resource", summary="Node kirana-worker", data=node), 4000)
    assert len(json.dumps({"summary": small.summary, "data": small.data, "notes": small.notes})) <= 4000
    assert "truncated_json" in small.data
    assert any("cut to" in note for note in small.notes)


# 2. Eval hygiene must not be bypassed by spelling the path differently.


@pytest.mark.parametrize(
    "path",
    [
        "./infra/k8s/incidents/bad-deploy/ground-truth.yaml",
        "/infra/k8s/incidents/bad-deploy/ground-truth.yaml",
        "docs/../infra/k8s/incidents/bad-deploy/ground-truth.yaml",
        "backend/../docs/decisions.md",
        "../outside-the-repo.txt",
    ],
)
def test_answer_paths_are_refused_in_any_spelling(path: str) -> None:
    ctx = make_context(code=FakeCode(files={"infra/k8s/incidents/bad-deploy/ground-truth.yaml": "answer"}))
    result = run_tool(BY_NAME["read_file"], ctx, {"path": path})
    assert result.error and "not readable" in result.error


# 3. NaN from Prometheus (no traffic) must not reach the summary or the JSON.


def test_nan_points_are_dropped_and_an_all_nan_series_is_noted() -> None:
    nan = float("nan")
    series = [
        Series({"uri": "/orders"}, [(at(3), 0.2), (at(2), nan), (at(1), 0.4)]),
        Series({"uri": "/idle"}, [(at(2), nan), (at(1), nan)]),
    ]
    r = run_tool(BY_NAME["query_metrics"], make_context(metrics=FakeMetrics(series)), {"promql": "p95"})
    assert [row["labels"]["uri"] for row in r.data["series"]] == ["/orders"]
    assert r.data["series"][0]["max"] == 0.4
    assert any("no numeric values" in n for n in r.notes)
    assert "NaN" not in json.dumps(r.data) and "nan" not in json.dumps(r.data)


# 4. A Tempo failure is a readable failed result, not a crash (covered with the adapters in
#    test_adapters.py: test_tempo_errors_become_source_errors).

# 5. Error text reaching the model is short and redacted.


def test_error_text_is_one_short_redacted_line() -> None:
    def failing(ctx: object, args: object) -> ToolResult:
        raise ValueError("Forbidden: token=abc123\nHTTP response headers: " + "h" * 5000)

    spec = ToolSpec("failing", "test", BY_NAME["list_alerts"].input_model, failing)
    result = run_tool(spec, make_context(), {})
    assert result.error is not None
    assert "\n" not in result.error and len(result.error) <= 300
    assert "abc123" not in result.error and "abc123" not in result.summary


# 6. Tools accept an absolute window, so the model can look at a period in the past.


def test_an_absolute_window_is_passed_to_the_source() -> None:
    logs = FakeLogs()
    ctx = make_context(logs=logs)
    start, end = (NOW - timedelta(days=1)).isoformat(), (NOW - timedelta(days=1, hours=-1)).isoformat()
    r = run_tool(BY_NAME["search_logs"], ctx, {"start": start, "end": end})
    assert r.error is None
    assert "2026-12-12 10:00:00Z to 2026-12-12 11:00:00Z" in " ".join(r.notes)


def test_impossible_windows_are_refused_with_a_clear_message() -> None:
    ctx = make_context()
    assert "not before" in str(
        run_tool(BY_NAME["get_changes"], ctx, {"start": NOW.isoformat(), "end": at(10).isoformat()}).error
    )
    assert "longer than 7 days" in str(
        run_tool(
            BY_NAME["get_changes"], ctx, {"start": at(60 * 24 * 9).isoformat(), "end": NOW.isoformat()}
        ).error
    )
    assert "OR minutes_back" in str(
        run_tool(BY_NAME["get_changes"], ctx, {"start": at(10).isoformat(), "minutes_back": 5}).error
    )


def test_window_defaults_to_the_investigation_window() -> None:
    ctx = make_context()
    assert window(ctx, WindowArgs()) == ctx.window


# 7. Rollbacks are recognised; a rollout's own scale steps are not listed twice.


def _rs(name: str, created: str, revision: str, image: str, cause: str = "") -> dict[str, object]:
    return {
        "metadata": {
            "name": name,
            "namespace": "kirana",
            "creationTimestamp": created,
            "ownerReferences": [{"kind": "Deployment", "name": "backend-web"}],
            "annotations": {
                "deployment.kubernetes.io/revision": revision,
                "kubernetes.io/change-cause": cause,
            },
        },
        "spec": {"template": {"spec": {"containers": [{"image": image}]}}},
    }


def _scale(minutes_ago: float, rs: str, direction: str, frm: int, to: int) -> LogLine:
    msg = f"Scaled {direction} replica set {rs} from {frm} to {to}"
    return LogLine(at(minutes_ago), {"namespace": "kirana"}, json.dumps({"name": "backend-web", "msg": msg}))


def test_get_changes_recognises_a_rollback_and_drops_rollout_steps() -> None:
    old = _rs("backend-web-old", "2026-12-12T08:00:00Z", "30", "img:good", "deploy good")  # created yesterday
    new = _rs(
        "backend-web-new", "2026-12-13T09:40:00Z", "31", "img:bad", "deploy bad"
    )  # created in the window
    events = [
        _scale(19, "backend-web-new", "up", 0, 2),  # part of the bad rollout: skipped
        _scale(18, "backend-web-old", "down", 2, 0),  # the rollout's old side scaling down: scaling
        _scale(5, "backend-web-old", "up", 0, 2),  # rollout undo: re-activates the old ReplicaSet
    ]
    ctx = make_context(cluster=FakeCluster({"ReplicaSet": [old, new]}), logs=FakeLogs(events))
    changes = run_tool(BY_NAME["get_changes"], ctx, {}).data["changes"]

    assert [c["kind"] for c in changes] == ["rollout", "scaling", "rollback"]
    rollback = changes[-1]
    assert "revision 30, image img:good" in rollback["detail"] and rollback["change_cause"] == "deploy good"


# 8. get_events filters by reason in the query, so rare events aren't lost among 1000 lines.


def test_get_events_filters_reason_and_type_in_the_query() -> None:
    logs = FakeLogs()
    run_tool(BY_NAME["get_events"], make_context(logs=logs), {"reason": "BackOff", "warnings_only": True})
    assert logs.queries[0].endswith('|= "\\"reason\\":\\"BackOff\\"" |= "\\"type\\":\\"Warning\\""')


# 9. Text from the model is escaped before it goes into TraceQL.


def test_traceql_input_is_escaped_and_service_names_are_checked() -> None:
    traces = FakeTraces()
    run_tool(BY_NAME["search_traces"], make_context(traces=traces), {"span_name": 'HTTP "POST" payment.mock'})
    assert traces.queries[0] == '{ name =~ ".*HTTP\\\\ \\"POST\\"\\\\ payment\\\\.mock.*" }'

    bad = run_tool(BY_NAME["search_traces"], make_context(), {"service": 'x" || true || "'})
    assert bad.error and "invalid arguments" in bad.error


# 10. Halving the same list several times leaves ONE honest note.


def test_fit_writes_one_note_per_list_with_the_real_count() -> None:
    big = ToolResult(tool="t", summary="s", data={"items": [{"line": "x" * 100} for _ in range(200)]})
    small = fit(big, 3000)
    item_notes = [n for n in small.notes if "'items'" in n]
    assert len(item_notes) == 1
    assert item_notes[0] == f"{200 - len(small.data['items'])} of 200 items in 'items' not shown"


# 11. get_ci_runs reads at most 3 runs (GitHub without a token allows 60 calls an hour).
#     Covered in test_adapters.py: test_github_ci_runs_reads_at_most_three_runs_and_caches.

# 12. A line number past the end of the file is said, not silently empty.


def test_read_file_past_the_end_shows_the_end_and_says_so() -> None:
    ctx = make_context(code=FakeCode(files={"a/B.java": "\n".join(f"line {n}" for n in range(1, 31))}))
    r = run_tool(BY_NAME["read_file"], ctx, {"path": "a/B.java", "around_line": 500})
    assert r.data["lines"][-1].strip().startswith("30")
    assert r.notes[0] == "line 500 is past the end: the file has 30 lines"
