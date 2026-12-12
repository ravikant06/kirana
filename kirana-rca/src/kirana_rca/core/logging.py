"""Logging: one JSON object per line on stderr, in Elastic Common Schema (ECS).

Same shape as the backend's and kirana-ai's logs, so the cluster's log pipeline (Alloy -> Loki)
parses them without changes: `log.level` and `service.name` become labels, `trace.id` becomes
structured metadata (a log line links to its trace in Grafana).

    {"@timestamp": "...", "log": {"level": "INFO", "logger": "kirana_rca.health"},
     "service": {"name": "kirana-rca", "node": {"name": "<pod or host>"}},
     "message": "...", "trace.id": "<32 hex>", "span.id": "<16 hex>", "ecs": {"version": "8.11"}}

RCA_LOG_FORMAT=text gives plain lines for reading in a terminal.

Logs go to stderr, the CLI's results to stdout, so they don't mix in a terminal. Kubernetes keeps
both streams, so Alloy ships the logs to Loki either way.
"""

import json
import logging
import os
import sys
from datetime import UTC, datetime

from opentelemetry import trace

from kirana_rca.core.settings import Settings

SERVICE = "kirana-rca"
_NODE = os.getenv("HOSTNAME", "local")  # the pod name in Kubernetes

# Attributes every LogRecord has; anything else came from `extra={...}` and is logged as a field.
_STANDARD = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {"message", "asctime", "taskName"}


class EcsFormatter(logging.Formatter):
    """Formats a log record as one ECS JSON line."""

    def format(self, record: logging.LogRecord) -> str:
        """Turn one log record into one JSON line.

        Input:  record (message, level, logger name, extra fields, exception if any).
        Output: a JSON string with @timestamp, log.level, service.name, message, trace.id
                (when a span is active), the extra fields, and error details (when an exception).
        """
        # The fields every line has.
        out: dict[str, object] = {
            "@timestamp": datetime.fromtimestamp(record.created, UTC).isoformat().replace("+00:00", "Z"),
            "log": {"level": record.levelname, "logger": record.name},
            "service": {"name": SERVICE, "node": {"name": _NODE}},
            "message": record.getMessage(),
        }
        # The trace this line belongs to, if a span is active (links the line to Tempo).
        span = trace.get_current_span().get_span_context()
        if span.is_valid:
            out["trace.id"] = format(span.trace_id, "032x")
            out["span.id"] = format(span.span_id, "016x")
        # Fields passed with extra={"investigation.id": ...}.
        for key, value in vars(record).items():
            if key not in _STANDARD and not key.startswith("_"):
                out[key] = value
        if record.exc_info and record.exc_info[0] is not None:
            out["error"] = {
                "type": record.exc_info[0].__name__,
                "message": str(record.exc_info[1]),
                "stack_trace": self.formatException(record.exc_info),
            }
        out["ecs"] = {"version": "8.11"}
        return json.dumps(out, default=str)


class TextFormatter(logging.Formatter):
    """Plain lines for a terminal, with the extra fields at the end as key=value."""

    def format(self, record: logging.LogRecord) -> str:
        """Turn one log record into one readable line.

        Input:  record.
        Output: "2026-12-13 10:00:00 INFO kirana_rca.health: check done check=postgres ok=True".
        """
        line = super().format(record)
        # Fields passed with extra={...} (the same ones the JSON format shows).
        extras = {k: v for k, v in vars(record).items() if k not in _STANDARD and not k.startswith("_")}
        if extras:
            line += " " + " ".join(f"{k}={v}" for k, v in extras.items())
        return line


def setup_logging(settings: Settings) -> None:
    """Send every logger to stderr in the configured format. Call once at startup.

    Input:  settings (RCA_LOG_FORMAT: ecs or text; RCA_LOG_LEVEL).
    Output: none; configures the root logger.
    """
    handler = logging.StreamHandler(sys.stderr)
    if settings.rca_log_format == "ecs":
        handler.setFormatter(EcsFormatter())
    else:
        handler.setFormatter(TextFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(settings.rca_log_level)
    # Libraries that log every HTTP request at INFO: keep their warnings only.
    for noisy in ("httpx", "httpcore", "urllib3", "kubernetes"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
