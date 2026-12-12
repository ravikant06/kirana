"""`rca check`: is everything the agent depends on reachable, and is its access really read-only?

Each check returns a CheckResult instead of raising, so one broken dependency doesn't hide the
others. The Kubernetes check *proves* least privilege: it asks the API server whether the agent's
identity may create pods, read Secrets or exec into pods, and fails if any answer is "yes".
"""

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx
from kubernetes import client, config
from opentelemetry import trace
from sqlalchemy import create_engine, text

from kirana_rca.core import telemetry
from kirana_rca.core.settings import Settings

log = logging.getLogger(__name__)


@dataclass
class CheckResult:
    """The outcome of one check.

    name:   which dependency ("postgres", "kubernetes", ...).
    ok:     True when the dependency works as expected.
    detail: one line for the person reading it ("schema rca, migration 0001", or what is wrong).
    """

    name: str
    ok: bool
    detail: str


# --- evidence sources -------------------------------------------------------------------------


def _http_ready(settings: Settings, name: str, base_url: str, path: str) -> CheckResult:
    """Ask an HTTP service whether it is ready.

    Input:  settings (timeout, optional basic auth), name of the check, base URL, readiness path.
    Output: CheckResult: ok when GET <base_url><path> answers 200.
    """
    url = base_url.rstrip("/") + path
    response = httpx.get(url, auth=settings.basic_auth(), timeout=settings.http_timeout_seconds)
    if response.status_code == 200:
        return CheckResult(name, True, "ready")
    return CheckResult(name, False, f"{path} answered {response.status_code}")


def check_prometheus(settings: Settings) -> CheckResult:
    """Input: settings (PROMETHEUS_URL). Output: ok when Prometheus answers /-/ready."""
    return _http_ready(settings, "prometheus", settings.prometheus_url, "/-/ready")


def check_loki(settings: Settings) -> CheckResult:
    """Input: settings (LOKI_URL). Output: ok when Loki answers /ready."""
    return _http_ready(settings, "loki", settings.loki_url, "/ready")


def check_tempo(settings: Settings) -> CheckResult:
    """Input: settings (TEMPO_URL). Output: ok when Tempo answers /ready."""
    return _http_ready(settings, "tempo", settings.tempo_url, "/ready")


# --- database ---------------------------------------------------------------------------------


def check_postgres(settings: Settings) -> CheckResult:
    """Check the database: can kirana_rca connect, and is schema rca migrated?

    Input:  settings (DATABASE_URL).
    Output: CheckResult: ok when connected in schema rca with a migration applied;
            detail = "schema rca, migration 0001", or what is missing.
    """
    # Connect with the agent's own role (it can only see schema rca).
    engine = create_engine(settings.database_url.get_secret_value(), pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            # Which schema do unqualified names resolve to? Must be rca (search_path).
            schema = conn.execute(text("SELECT current_schema()")).scalar_one()
            # Which Alembic migration is applied? None means `make migrate` never ran.
            version = conn.execute(text("SELECT version_num FROM rca.alembic_version")).scalar_one_or_none()
    finally:
        engine.dispose()  # a one-off check: don't keep a connection pool around

    if version is None:
        return CheckResult("postgres", False, "no migration applied (run: make migrate)")
    return CheckResult("postgres", schema == "rca", f"schema {schema}, migration {version}")


# --- kubernetes -------------------------------------------------------------------------------


def kube_api_client(settings: Settings) -> client.ApiClient:
    """Build a Kubernetes API client with the agent's identity.

    Input:  settings (KUBE_CONTEXT, KUBE_IMPERSONATE).
    Output: an ApiClient. In a pod: the ServiceAccount's own token (in-cluster config).
            On the Mac: the kubeconfig context, with every request sent as the read-only
            ServiceAccount (the Impersonate-User header).
    """
    # Where do the credentials come from: a kubeconfig context (Mac) or the pod (cluster)?
    if settings.kube_context:
        config.load_kube_config(context=settings.kube_context)
    else:
        config.load_incluster_config()

    api = client.ApiClient()
    # Act as the read-only identity even if the kubeconfig belongs to an admin.
    if settings.kube_impersonate:
        api.set_default_header("Impersonate-User", settings.kube_impersonate)
    return api


def _may(api: client.ApiClient, verb: str, resource: str, subresource: str = "", group: str = "") -> bool:
    """Ask the API server whether this identity may do something in namespace kirana.

    Input:  api (the identity), verb ("list", "create"...), resource ("pods"...), optional
            subresource ("exec"), API group ("" for core resources, "apps" for deployments).
    Output: True if allowed, False if denied.
    """
    review = client.V1SelfSubjectAccessReview(
        spec=client.V1SelfSubjectAccessReviewSpec(
            resource_attributes=client.V1ResourceAttributes(
                namespace="kirana", verb=verb, group=group, resource=resource, subresource=subresource or None
            )
        )
    )
    result = client.AuthorizationV1Api(api).create_self_subject_access_review(review)
    return result.status is not None and bool(result.status.allowed)


def check_kubernetes(settings: Settings) -> CheckResult:
    """Check that the agent can read the cluster, and that it can do nothing else.

    Input:  settings (how to reach Kubernetes and as whom).
    Output: CheckResult: ok only when every answer matches what we expect (read allowed,
            create / Secrets / exec denied). An extra right is a failure, marked "(WRONG)".
    """
    api = kube_api_client(settings)

    # A real read, not only a question: proves the connection and the identity work.
    client.CoreV1Api(api).list_namespaced_pod("kirana", limit=1)

    # (label, verb, resource, subresource, should it be allowed?)
    expected = [
        ("read pods", "list", "pods", "", True),
        ("create pods", "create", "pods", "", False),
        ("read secrets", "get", "secrets", "", False),
        ("pods/exec", "create", "pods", "exec", False),
    ]

    # Ask about each permission and compare with what it should be.
    parts, ok = [], True
    for label, verb, resource, sub, should in expected:
        allowed = _may(api, verb, resource, sub)
        ok = ok and allowed == should
        word = "allowed" if allowed else "denied"
        parts.append(f"{label}: {word}{'' if allowed == should else ' (WRONG)'}")
        if allowed != should:
            log.warning("unexpected permission", extra={"permission": label, "allowed": allowed})
    return CheckResult("kubernetes", ok, " · ".join(parts))


# --- telemetry --------------------------------------------------------------------------------


def check_telemetry(settings: Settings) -> CheckResult:
    """Prove the whole tracing path: send one span, then find it in Tempo.

    Input:  settings (OTLP endpoint, TEMPO_URL).
    Output: CheckResult: ok when Tempo returns the span within 20 s; "off" (still ok) when no
            OTLP endpoint is configured.
    """
    if not telemetry.tracing_enabled(settings):
        return CheckResult("telemetry", True, "off (no OTLP endpoint configured)")

    # Create one span and remember its trace id.
    with trace.get_tracer("kirana_rca.health").start_as_current_span("rca.check") as span:
        trace_id = format(span.get_span_context().trace_id, "032x")

    # Send it now instead of waiting for the next batch.
    provider = trace.get_tracer_provider()
    if hasattr(provider, "force_flush"):
        provider.force_flush()

    # Poll Tempo: the collector batches and Tempo needs a few seconds to make it searchable.
    url = f"{settings.tempo_url.rstrip('/')}/api/v2/traces/{trace_id}"
    for attempt in range(1, 21):
        response = httpx.get(url, auth=settings.basic_auth(), timeout=settings.http_timeout_seconds)
        if response.status_code == 200:
            return CheckResult("telemetry", True, f"span visible in Tempo (trace {trace_id})")
        log.debug("span not in Tempo yet", extra={"trace_id": trace_id, "attempt": attempt})
        time.sleep(1)
    return CheckResult("telemetry", False, f"span {trace_id} not found in Tempo after 20 s")


# --- all --------------------------------------------------------------------------------------

CHECKS: list[Callable[[Settings], CheckResult]] = [
    check_prometheus,
    check_loki,
    check_tempo,
    check_postgres,
    check_kubernetes,
    check_telemetry,
]


def run_all(settings: Settings) -> list[CheckResult]:
    """Run every check, one after the other.

    Input:  settings.
    Output: one CheckResult per check, in order. A check that raises becomes a failed result,
            so one broken dependency never hides the others.
    """
    results = []
    for check in CHECKS:
        name = check.__name__.removeprefix("check_")
        started = time.monotonic()
        try:
            result = check(settings)
        except Exception as e:
            # Turn the error into a readable one-line failure.
            result = CheckResult(name, False, f"{type(e).__name__}: {str(e).splitlines()[0][:160]}")
        duration_ms = round((time.monotonic() - started) * 1000)

        # One log line per check: what, result, how long (useful when it fails inside a pod).
        log.info(
            "check done",
            extra={"check": name, "ok": result.ok, "duration_ms": duration_ms, "detail": result.detail},
        )
        results.append(result)
    return results
