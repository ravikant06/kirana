"""Logging: one JSON object per line on stdout, in Elastic Common Schema (ECS).

Same shape as the backend's and kirana-ai's logs, so the cluster's log pipeline (Alloy -> Loki)
parses them without changes: `log.level` and `service.name` become labels, `trace.id` becomes
structured metadata (a log line links to its trace in Grafana).

    {"@timestamp": "...", "log": {"level": "INFO", "logger": "kirana_rca.health"},
     "service": {"name": "kirana-rca", "node": {"name": "<pod or host>"}},
     "message": "...", "trace.id": "<32 hex>", "span.id": "<16 hex>", "ecs": {"version": "8.11"}}

RCA_LOG_FORMAT=text gives plain lines for reading in a terminal.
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
    def format(self, record: logging.LogRecord) -> str:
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


def setup_logging(settings: Settings) -> None:
    """Send every logger to stdout in the configured format. Call once at startup."""
    handler = logging.StreamHandler(sys.stdout)
    if settings.rca_log_format == "ecs":
        handler.setFormatter(EcsFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(settings.rca_log_level)
    # Libraries that log every HTTP request at INFO: keep their warnings only.
    for noisy in ("httpx", "httpcore", "urllib3", "kubernetes"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
