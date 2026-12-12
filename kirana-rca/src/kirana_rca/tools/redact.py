"""Secret redaction: applied to every tool's output before anything reaches an LLM.

Logs, ConfigMaps and diffs can contain secrets by accident (a token in a log line, a password in a
connection string). This replaces anything that looks like a secret with "[REDACTED]". It errs on
the side of hiding too much: a hidden token costs nothing, a leaked one costs a lot.
"""

import re
from typing import Any

REDACTED = "[REDACTED]"

# Each pattern finds one kind of secret. Kept simple and readable on purpose.
_PATTERNS: list[re.Pattern[str]] = [
    # key=value or "key": "value" where the key name says it's secret.
    re.compile(
        r"""(?ix)
        (["']?\b(?:password|passwd|pwd|secret|token|api[_-]?key|apikey|access[_-]?key|
                   private[_-]?key|client[_-]?secret|authorization|auth[_-]?token)\b["']?
         \s*[:=]\s*["']?)
        ((?:bearer\s+)?[^"'\s,}]+)     # the value; "Bearer <token>" counts as one value
        """
    ),
    # Bearer tokens in headers.
    re.compile(r"(?i)(\bbearer\s+)([A-Za-z0-9\-._~+/]+=*)"),
    # Credentials inside a URL: scheme://user:password@host
    re.compile(r"(?i)(\b[a-z][a-z0-9+.\-]*://[^/\s:@]+:)([^@\s/]+)(@)"),
]

# Whole-value patterns: tokens recognisable by their shape alone.
_WHOLE: list[re.Pattern[str]] = [
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}\b"),  # JWT
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),  # AWS access key id
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"),  # Google API key
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),  # GitHub token
    re.compile(r"\blsv2_[A-Za-z0-9_]{20,}\b"),  # LangSmith key
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
]


def redact_text(text: str) -> str:
    """Hide anything that looks like a secret in a string.

    Input:  text (a log line, a diff, a value).
    Output: the same text with secrets replaced by [REDACTED].
    """
    # Keep the key name, hide the value: "password=abc" -> "password=[REDACTED]".
    text = _PATTERNS[0].sub(lambda m: m.group(1) + REDACTED, text)
    text = _PATTERNS[1].sub(lambda m: m.group(1) + REDACTED, text)
    text = _PATTERNS[2].sub(lambda m: m.group(1) + REDACTED + m.group(3), text)
    # Tokens recognisable by shape are hidden whole.
    for pattern in _WHOLE:
        text = pattern.sub(REDACTED, text)
    return text


def redact(value: Any) -> Any:
    """Redact every string inside a value, however deeply nested.

    Input:  a string, number, list or dict (a tool's data).
    Output: the same structure with every string passed through redact_text.
    """
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {k: redact(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    return value
