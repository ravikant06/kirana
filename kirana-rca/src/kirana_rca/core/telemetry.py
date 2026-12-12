"""Tracing: OpenTelemetry spans sent over OTLP/HTTP to the cluster's collector (Alloy -> Tempo).

The agent's spans then sit in the same Tempo as Kirana's own traces, so one investigation can be
followed next to the requests it looked at. From R1 every graph node, LLM call and tool call is a
span (LangSmith shows the LLM detail; this links the agent to the platform).

Off when no endpoint is configured (tests, CI). A short-lived process like the CLI must call
`shutdown_telemetry()` before exiting, or the last batch of spans is lost.
"""

import logging

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from kirana_rca import __version__
from kirana_rca.core.settings import Settings

log = logging.getLogger(__name__)

_provider: TracerProvider | None = None


def setup_telemetry(settings: Settings) -> None:
    """Install the tracer provider once. Spans are exported only if an endpoint is set.

    Input:  settings (OTEL_EXPORTER_OTLP_TRACES_ENDPOINT, OTEL_SERVICE_NAME).
    Output: none; sets the global tracer provider (a second call does nothing).
    """
    global _provider
    if _provider is not None:
        return

    # Every span carries the service's name and version (how Tempo groups them).
    resource = Resource.create({"service.name": settings.otel_service_name, "service.version": __version__})
    _provider = TracerProvider(resource=resource)

    if settings.otel_exporter_otlp_traces_endpoint:
        exporter = OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_traces_endpoint)
        # Batching: spans are sent on a background thread, so tracing never slows the agent down.
        _provider.add_span_processor(BatchSpanProcessor(exporter))
        log.info("tracing on", extra={"otlp_endpoint": settings.otel_exporter_otlp_traces_endpoint})
    else:
        log.info("tracing off (no OTLP endpoint)")

    trace.set_tracer_provider(_provider)


def tracing_enabled(settings: Settings) -> bool:
    """Input: settings. Output: True when an OTLP endpoint is configured (spans are sent)."""
    return bool(settings.otel_exporter_otlp_traces_endpoint)


def shutdown_telemetry() -> None:
    """Send any spans still waiting in the batch, then stop. Safe to call more than once.

    Input:  none.
    Output: none.
    """
    if _provider is not None:
        _provider.force_flush()
        _provider.shutdown()
