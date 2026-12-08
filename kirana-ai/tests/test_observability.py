"""K5: ECS log lines, and the backend's trace continued from a Kafka record's traceparent header."""
import json
import logging

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider

from kirana_ai import observability

TRACE_ID = "4bf92f3577b34da6a3ce929d0e0e4736"
PARENT = f"00-{TRACE_ID}-00f067aa0ba902b7-01"


def _line(message: str, **extra) -> dict:
    record = logging.LogRecord("kirana_ai.catalog", logging.INFO, __file__, 1, message, None, None)
    for key, value in extra.items():
        setattr(record, key, value)
    return json.loads(observability.EcsFormatter().format(record))


def test_ecs_line_has_the_same_shape_as_the_backends():
    line = _line("indexed product 7", **{"product.id": 7})
    assert line["log"] == {"level": "INFO", "logger": "kirana_ai.catalog"}
    assert line["service"]["name"] == "kirana-ai"
    assert line["message"] == "indexed product 7"
    assert line["product.id"] == 7                     # extra={...} fields are kept
    assert "trace.id" not in line                      # no span, no trace id
    assert line["ecs"] == {"version": "8.11"}


def test_a_kafka_records_traceparent_becomes_the_trace_id_of_the_lines_logged_while_handling_it():
    trace.set_tracer_provider(TracerProvider())
    headers = [("event-id", b"e-1"), ("traceparent", PARENT.encode())]
    with observability.continue_trace_from_kafka(headers, "consume catalog.v1"):
        line = _line("p0@3 7 -> indexed")
    assert line["trace.id"] == TRACE_ID                # the producer's trace, continued
    assert line["span.id"] != "00f067aa0ba902b7"       # our own child span


def test_a_record_without_traceparent_starts_a_new_trace():
    trace.set_tracer_provider(TracerProvider())
    with observability.continue_trace_from_kafka([("event-id", b"e-2")], "consume kb.documents.v1"):
        line = _line("indexed")
    assert len(line["trace.id"]) == 32 and line["trace.id"] != TRACE_ID
