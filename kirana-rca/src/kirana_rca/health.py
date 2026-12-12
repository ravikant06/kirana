"""`rca check`: is everything the agent depends on reachable, and is its access really read-only?

Each check returns a CheckResult instead of raising, so one broken dependency doesn't hide the
others. The Kubernetes check *proves* least privilege: it asks the API server whether the agent's
identity may create pods, read Secrets or exec into pods, and fails if any answer is "yes".
"""

import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx
from kubernetes import client, config
from opentelemetry import trace
from sqlalchemy import create_engine, text

from kirana_rca.core import telemetry
from kirana_rca.core.settings import Settings


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str


# --- evidence sources -------------------------------------------------------------------------


def _http_ready(settings: Settings, name: str, base_url: str, path: str) -> CheckResult:
    """GET <base_url><path>; 200 means the service is up and answering."""
    url = base_url.rstrip("/") + path
    response = httpx.get(url, auth=settings.basic_auth(), timeout=settings.http_timeout_seconds)
    if response.status_code == 200:
        return CheckResult(name, True, "ready")
    return CheckResult(name, False, f"{path} answered {response.status_code}")


def check_prometheus(settings: Settings) -> CheckResult:
    return _http_ready(settings, "prometheus", settings.prometheus_url, "/-/ready")


def check_loki(settings: Settings) -> CheckResult:
    return _http_ready(settings, "loki", settings.loki_url, "/ready")


def check_tempo(settings: Settings) -> CheckResult:
    return _http_ready(settings, "tempo", settings.tempo_url, "/ready")


# --- database ---------------------------------------------------------------------------------


def check_postgres(settings: Settings) -> CheckResult:
    """Connect as kirana_rca and read the applied migration from schema rca."""
    engine = create_engine(settings.database_url.get_secret_value(), pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            schema = conn.execute(text("SELECT current_schema()")).scalar_one()
            version = conn.execute(text("SELECT version_num FROM rca.alembic_version")).scalar_one_or_none()
    finally:
        engine.dispose()
    if version is None:
        return CheckResult("postgres", False, "no migration applied (run: make migrate)")
    return CheckResult("postgres", schema == "rca", f"schema {schema}, migration {version}")


# --- kubernetes -------------------------------------------------------------------------------


def kube_api_client(settings: Settings) -> client.ApiClient:
    """An API client with the agent's identity.

    In a pod: the ServiceAccount's token (in-cluster config). On the Mac: the kubeconfig context,
    with every request sent as the read-only ServiceAccount (Impersonate-User header).
    """
    if settings.kube_context:
        config.load_kube_config(context=settings.kube_context)
    else:
        config.load_incluster_config()
    api = client.ApiClient()
    if settings.kube_impersonate:
        api.set_default_header("Impersonate-User", settings.kube_impersonate)
    return api


def _may(api: client.ApiClient, verb: str, resource: str, subresource: str = "", group: str = "") -> bool:
    """Ask the API server: may this identity do <verb> on <resource> in namespace kirana?

    `group` is the API group: "" for core resources (pods, secrets), "apps" for deployments.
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
    api = kube_api_client(settings)
    client.CoreV1Api(api).list_namespaced_pod("kirana", limit=1)  # a real read, not only a question
    # (label, verb, resource, subresource, should it be allowed?)
    expected = [
        ("read pods", "list", "pods", "", True),
        ("create pods", "create", "pods", "", False),
        ("read secrets", "get", "secrets", "", False),
        ("pods/exec", "create", "pods", "exec", False),
    ]
    parts, ok = [], True
    for label, verb, resource, sub, should in expected:
        allowed = _may(api, verb, resource, sub)
        ok = ok and allowed == should
        word = "allowed" if allowed else "denied"
        parts.append(f"{label}: {word}{'' if allowed == should else ' (WRONG)'}")
    return CheckResult("kubernetes", ok, " · ".join(parts))


# --- telemetry --------------------------------------------------------------------------------


def check_telemetry(settings: Settings) -> CheckResult:
    """Send one span and wait until Tempo can return it: proves the whole tracing path."""
    if not telemetry.tracing_enabled(settings):
        return CheckResult("telemetry", True, "off (no OTLP endpoint configured)")
    with trace.get_tracer("kirana_rca.health").start_as_current_span("rca.check") as span:
        trace_id = format(span.get_span_context().trace_id, "032x")
    provider = trace.get_tracer_provider()
    if hasattr(provider, "force_flush"):
        provider.force_flush()
    url = f"{settings.tempo_url.rstrip('/')}/api/v2/traces/{trace_id}"
    for _ in range(20):  # the collector batches; Tempo needs a few seconds to make it searchable
        response = httpx.get(url, auth=settings.basic_auth(), timeout=settings.http_timeout_seconds)
        if response.status_code == 200:
            return CheckResult("telemetry", True, f"span visible in Tempo (trace {trace_id})")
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
    results = []
    for check in CHECKS:
        name = check.__name__.removeprefix("check_")
        try:
            results.append(check(settings))
        except Exception as e:  # one failing dependency must not stop the other checks
            results.append(CheckResult(name, False, f"{type(e).__name__}: {str(e).splitlines()[0][:160]}"))
    return results
