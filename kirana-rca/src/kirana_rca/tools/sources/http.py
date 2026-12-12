"""A small HTTP helper shared by the Loki, Prometheus, Tempo and GitHub adapters."""

import logging
import time
from typing import Any

import httpx

log = logging.getLogger(__name__)


class SourceError(Exception):
    """A data source could not answer (unreachable, error status, bad response).

    Tools catch it and turn it into a failed ToolResult that the model can read.
    """


def get_json(
    client: httpx.Client,
    url: str,
    params: dict[str, Any] | None = None,
    source: str = "",
    not_found_is_none: bool = False,
) -> Any:
    """GET a URL and return its JSON body.

    Input:  client (base URL, auth, timeout set), url (path or full URL), params, source name for
            logs, not_found_is_none (True: a 404 returns None instead of raising).
    Output: the decoded JSON (or None on a 404 when allowed).
    Raises: SourceError on a network error or another non-2xx answer.
    """
    started = time.monotonic()
    try:
        response = client.get(url, params=params)
    except httpx.HTTPError as e:
        raise SourceError(f"{source} unreachable: {type(e).__name__}") from e
    duration_ms = round((time.monotonic() - started) * 1000)
    log.debug(
        "source call", extra={"source": source, "status": response.status_code, "duration_ms": duration_ms}
    )

    if response.status_code == 404 and not_found_is_none:
        return None
    if response.status_code >= 400:
        # Keep the first line of the body: usually the reason (a query syntax error, a 404).
        body = response.text.strip().splitlines()[0][:200] if response.text.strip() else ""
        raise SourceError(f"{source} answered {response.status_code}: {body}")
    return response.json()
