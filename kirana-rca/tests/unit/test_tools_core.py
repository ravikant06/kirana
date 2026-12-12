"""The rules every tool follows (runner, redaction, size limit, eval hygiene), tested once."""

from kirana_rca.tools.models import ToolResult
from kirana_rca.tools.redact import REDACTED, redact, redact_text
from kirana_rca.tools.registry import BY_NAME, TOOLS
from kirana_rca.tools.runner import ToolSpec, fit, run_tool
from kirana_rca.tools.sources.http import SourceError
from tests.unit.fakes import FakeCode, make_context

# --- redaction --------------------------------------------------------------------------------


def test_redaction_hides_secret_values_and_keeps_the_key_names() -> None:
    assert redact_text("password=hunter2 user=ravi") == f"password={REDACTED} user=ravi"
    assert (
        redact_text('{"api_key": "abc123", "level": "INFO"}')
        == f'{{"api_key": "{REDACTED}", "level": "INFO"}}'
    )
    assert redact_text("Authorization: Bearer eyJabc.def") == f"Authorization: {REDACTED}"


def test_redaction_hides_tokens_by_their_shape() -> None:
    jwt = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJyYXZpIn0.c2lnbmF0dXJlc2lnbmF0dXJl"
    assert REDACTED in redact_text(f"token was {jwt}")
    assert REDACTED in redact_text("key AIzaSyD-rotated-2026-12-key-WRONG000000")
    assert (
        redact_text("postgresql://kirana_rca:s3cret@db:5432/kirana")
        == f"postgresql://kirana_rca:{REDACTED}@db:5432/kirana"
    )


def test_redaction_reaches_nested_values_and_leaves_normal_text() -> None:
    data = {"lines": ["ok", "secret: x1"], "n": 3, "inner": {"token": "t0k"}}
    assert redact(data) == {"lines": ["ok", f"secret: {REDACTED}"], "n": 3, "inner": {"token": "t0k"}}
    assert redact_text("Order 13704 placed, payment unavailable") == "Order 13704 placed, payment unavailable"


# --- runner -----------------------------------------------------------------------------------


def test_invalid_arguments_come_back_as_a_readable_failure() -> None:
    result = run_tool(BY_NAME["get_trace"], make_context(), {"trace_id": "not-hex"})
    assert result.error and "invalid arguments" in result.error and "trace_id" in result.error


def test_a_failing_source_becomes_a_failed_result_not_an_exception() -> None:
    def broken(ctx: object, args: object) -> ToolResult:
        raise SourceError("loki unreachable: ConnectError")

    spec = ToolSpec("broken", "test", BY_NAME["list_alerts"].input_model, broken)
    result = run_tool(spec, make_context(), {})
    assert result.error == "loki unreachable: ConnectError"
    assert result.summary.startswith("broken failed")


def test_an_unexpected_crash_is_also_a_result() -> None:
    def crash(ctx: object, args: object) -> ToolResult:
        raise KeyError("metadata")

    result = run_tool(
        ToolSpec("crash", "test", BY_NAME["list_alerts"].input_model, crash), make_context(), {}
    )
    assert result.error and "KeyError" in result.error


def test_results_are_redacted_by_the_runner() -> None:
    def leaky(ctx: object, args: object) -> ToolResult:
        return ToolResult(tool="leaky", summary="password=abc", data={"lines": ["token=xyz"]})

    result = run_tool(
        ToolSpec("leaky", "test", BY_NAME["list_alerts"].input_model, leaky), make_context(), {}
    )
    assert "abc" not in result.summary and "xyz" not in str(result.data)


def test_big_results_are_shrunk_and_say_what_was_left_out() -> None:
    big = ToolResult(tool="t", summary="s", data={"items": [{"line": "x" * 100} for _ in range(200)]})
    small = fit(big, 2000)
    assert len(small.model_dump_json()) < 2600
    assert len(small.data["items"]) < 200
    assert any("not shown" in note for note in small.notes)


# --- registry and eval hygiene ----------------------------------------------------------------


def test_sixteen_tools_each_with_a_description_and_input_schema() -> None:
    assert len(TOOLS) == 16
    for tool in TOOLS:
        assert len(tool.description) > 40, tool.name
        assert tool.input_model.model_json_schema()["type"] == "object"


def test_code_tools_refuse_the_paths_that_hold_the_answers() -> None:
    ctx = make_context(
        code=FakeCode(files={"infra/k8s/incidents/bad-deploy/ground-truth.yaml": "root_cause: ..."})
    )
    for path in (
        "infra/k8s/incidents/bad-deploy/ground-truth.yaml",
        "docs/stage-14.md",
        "docs/decisions.md",
        "kirana-rca/evals/x.py",
    ):
        result = run_tool(BY_NAME["read_file"], ctx, {"path": path})
        assert result.error and "not readable" in result.error, path
    # Search never lists them either.
    found = run_tool(BY_NAME["search_code"], ctx, {"query": "ground-truth"})
    assert found.data.get("matches", []) == []
