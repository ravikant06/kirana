"""Tracing: OpenTelemetry spans sent over OTLP/HTTP to the cluster's collector (Alloy -> Tempo).

The agent's spans then sit in the same Tempo as Kirana's own traces, so one investigation can be
followed next to the requests it looked at. From R1 every graph node, LLM call and tool call is a
span (LangSmith shows the LLM detail; this links the agent to the platform).

Off when no endpoint is configured (tests, CI). A short-lived process like the CLI must call
`shutdown_telemetry()` before exiting, or the last batch of spans is lost.
"""

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from kirana_rca import __version__
from kirana_rca.core.settings import Settings

_provider: TracerProvider | None = None


def setup_telemetry(settings: Settings) -> None:
    """Install the tracer provider once. Spans are exported only if an endpoint is set."""
    global _provider
    if _provider is not None:
        return
    resource = Resource.create({"service.name": settings.otel_service_name, "service.version": __version__})
    _provider = TracerProvider(resource=resource)
    if settings.otel_exporter_otlp_traces_endpoint:
        exporter = OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_traces_endpoint)
        # Batching: spans are sent on a background thread, so tracing never slows the agent down.
        _provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(_provider)


def tracing_enabled(settings: Settings) -> bool:
    return bool(settings.otel_exporter_otlp_traces_endpoint)


def shutdown_telemetry() -> None:
    """Send any spans still waiting in the batch, then stop. Safe to call more than once."""
    if _provider is not None:
        _provider.force_flush()
        _provider.shutdown()
