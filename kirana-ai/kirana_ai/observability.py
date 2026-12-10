"""
Logs and trace context (K5). One place for both, used by the API and the Kafka consumers.

Logs: LOG_FORMAT=ecs (set in the cluster) prints one JSON object per line in Elastic Common Schema,
the same shape as the backend's (Spring Boot's ECS format), so one query reads both services:

    {"@timestamp": "...", "log": {"level": "INFO", "logger": "kirana_ai.catalog"},
     "process": {"pid": 1, "thread": {"name": "MainThread"}},
     "service": {"name": "kirana-ai", "node": {"name": "<pod>"}},
     "message": "...", "trace.id": "<32 hex>", "span.id": "<16 hex>", "ecs": {"version": "8.11"}}

Unset (on the Mac): plain text, as before.

Traces: OpenTelemetry's W3C trace context. FastAPI requests continue an incoming `traceparent`
(or start a trace); httpx calls to Kirana's API send it on, so the backend's lines for a chat's
tool calls share the chat's trace id; Kafka consumers continue the `traceparent` header the
backend's relay put on catalog.v1 records.

K8: with OTEL_EXPORTER_OTLP_TRACES_ENDPOINT set (in the cluster: the collector, alloy-traces),
finished spans are sent over OTLP/HTTP in batches and end up in Tempo next to the backend's.
Unset (Mac, tests): spans are made for the log ids but not sent.
"""
import json
import logging
import os
import sys
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

SERVICE = "kirana-ai"
_NODE = os.getenv("HOSTNAME", "local")          # the pod name in Kubernetes
_propagator = TraceContextTextMapPropagator()
_setup_lock = threading.Lock()
_done = False

# Attributes every LogRecord has; anything else was passed with extra={...} and is logged too.
_STANDARD = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {"message", "asctime", "taskName"}


class EcsFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        out = {
            "@timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat().replace("+00:00", "Z"),
            "log": {"level": record.levelname, "logger": record.name},
            "process": {"pid": record.process, "thread": {"name": record.threadName}},
            "service": {"name": SERVICE, "node": {"name": _NODE}},
            "message": record.getMessage(),
        }
        span = trace.get_current_span().get_span_context()
        if span.is_valid:
            out["trace.id"] = format(span.trace_id, "032x")
            out["span.id"] = format(span.span_id, "016x")
        for key, value in vars(record).items():       # extra={"product.id": 7} → "product.id": 7
            if key not in _STANDARD and not key.startswith("_"):
                out[key] = value
        if record.exc_info:
            out["error"] = {"type": record.exc_info[0].__name__, "message": str(record.exc_info[1]),
                            "stack_trace": self.formatException(record.exc_info)}
        out["ecs"] = {"version": "8.11"}
        return json.dumps(out, default=str)


def setup(text_format: str = "%(asctime)s %(levelname)s %(name)s: %(message)s") -> None:
    """Configure logging and tracing once per process. Idempotent."""
    global _done
    with _setup_lock:
        if _done:
            return
        handler = logging.StreamHandler(sys.stdout)
        if os.getenv("LOG_FORMAT", "text").lower() == "ecs":
            handler.setFormatter(EcsFormatter())
        else:
            handler.setFormatter(logging.Formatter(text_format))
        root = logging.getLogger()
        root.handlers[:] = [handler]
        root.setLevel(logging.INFO)
        # uvicorn's loggers keep their own handlers: route them through ours (one format).
        for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
            logging.getLogger(name).handlers[:] = []
            logging.getLogger(name).propagate = True
        trace.set_tracer_provider(_tracer_provider())
        # Outgoing httpx calls (to Kirana's API) carry traceparent.
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        HTTPXClientInstrumentor().instrument()
        _done = True


def _tracer_provider() -> TracerProvider:
    """Every span sampled; exported only when the collector's address is set (K8)."""
    provider = TracerProvider(resource=Resource.create({"service.name": SERVICE}))
    if os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        # The exporter reads the endpoint from the environment. Batches: sending happens on a
        # background thread, so a slow collector never slows a chat down.
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    return provider


def instrument_fastapi(app) -> None:
    from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
    FastAPIInstrumentor.instrument_app(app, excluded_urls="health")


@contextmanager
def continue_trace_from_kafka(headers, span_name: str):
    """Runs the block in a span that continues the record's traceparent header (or a new trace)."""
    carrier = {k: (v.decode() if isinstance(v, bytes) else v) for k, v in (headers or []) if v is not None}
    context = _propagator.extract(carrier)
    with trace.get_tracer("kirana_ai.consumer").start_as_current_span(
            span_name, context=context, kind=trace.SpanKind.CONSUMER):
        yield
