"""Log lines have the ECS shape the cluster's log pipeline (Alloy -> Loki) expects."""

import json
import logging

from opentelemetry.sdk.trace import TracerProvider

from kirana_rca.core.logging import EcsFormatter, TextFormatter


def _line(message: str, **extra: object) -> dict[str, object]:
    record = logging.LogRecord("kirana_rca.test", logging.WARNING, __file__, 1, message, None, None)
    for key, value in extra.items():
        setattr(record, key, value)
    result: dict[str, object] = json.loads(EcsFormatter().format(record))
    return result


def test_line_has_the_fields_alloy_reads() -> None:
    line = _line("checked", **{"investigation.id": "abc"})
    assert line["log"] == {"level": "WARNING", "logger": "kirana_rca.test"}  # -> label `level`
    assert line["service"]["name"] == "kirana-rca"  # type: ignore[index]  # -> label `service_name`
    assert line["message"] == "checked"
    assert line["investigation.id"] == "abc"  # extra={...} fields are kept
    assert "trace.id" not in line  # no active span, no trace id


def test_line_carries_the_active_trace_id() -> None:
    tracer = TracerProvider().get_tracer("test")
    with tracer.start_as_current_span("investigate") as span:
        line = _line("inside a span")
    assert line["trace.id"] == format(span.get_span_context().trace_id, "032x")


def test_text_lines_show_the_extra_fields() -> None:
    record = logging.LogRecord("kirana_rca.health", logging.INFO, __file__, 1, "check done", None, None)
    record.check = "postgres"
    record.ok = True
    line = TextFormatter("%(levelname)s %(name)s: %(message)s").format(record)
    assert line == "INFO kirana_rca.health: check done check=postgres ok=True"
