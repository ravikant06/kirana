"""All configuration, read from the environment (and a local, git-ignored .env file).

Nothing else in kirana-rca reads os.environ: code asks for `get_settings()`. Every address and
credential comes from here, which is what lets the same code run on the Mac, in kind, or on
Cloud Run + GKE with different values and no code change.

Secrets are `SecretStr`: printing the settings shows '**********', never the value.
"""

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- general -----------------------------------------------------------------------------
    rca_env: Literal["local", "cluster", "ci"] = "local"
    rca_log_format: Literal["ecs", "text"] = "ecs"
    rca_log_level: str = "INFO"

    # --- evidence sources --------------------------------------------------------------------
    # On the Mac these go through Grafana's data-source proxy (http://localhost/grafana/...);
    # in the cluster they are the Services themselves. The code only ever sees a base URL.
    prometheus_url: str = "http://localhost/grafana/api/datasources/proxy/uid/prometheus"
    loki_url: str = "http://localhost/grafana/api/datasources/proxy/uid/loki"
    tempo_url: str = "http://localhost/grafana/api/datasources/proxy/uid/tempo"
    # Optional basic auth for those URLs ("user:password"): Grafana needs it, the Services don't.
    observability_basic_auth: SecretStr | None = None
    http_timeout_seconds: float = 10.0

    # --- database ----------------------------------------------------------------------------
    database_url: SecretStr = SecretStr("postgresql+psycopg://kirana_rca:kirana_rca@localhost:5432/kirana")

    # --- kubernetes --------------------------------------------------------------------------
    # Empty context = in-cluster ServiceAccount. Impersonation is used from the Mac, so the
    # agent runs with the read-only identity even though the person's kubeconfig is admin.
    kube_context: str = ""
    kube_impersonate: str = ""

    # --- telemetry ---------------------------------------------------------------------------
    # OTLP/HTTP traces endpoint (Alloy -> Tempo). Empty = tracing off.
    otel_exporter_otlp_traces_endpoint: str = ""
    otel_service_name: str = "kirana-rca"

    # --- LLM and LangSmith (used from R1) ----------------------------------------------------
    rca_model: str = "google_genai:gemini-3.5-flash"
    google_api_key: SecretStr | None = None
    langsmith_tracing: bool = False
    langsmith_api_key: SecretStr | None = None
    langsmith_project: str = "kirana-rca"

    # Derived values ------------------------------------------------------------------------
    def basic_auth(self) -> tuple[str, str] | None:
        """Split OBSERVABILITY_BASIC_AUTH into the form httpx wants.

        Input:  none (reads observability_basic_auth, e.g. "admin:kirana-grafana").
        Output: ("admin", "kirana-grafana"), or None when not set.
        """
        if self.observability_basic_auth is None:
            return None
        user, _, password = self.observability_basic_auth.get_secret_value().partition(":")
        return user, password

    def summary(self) -> dict[str, str]:
        """What is configured, safe to print (no secrets). Used by `rca check`.

        Input:  none.
        Output: {"env": ..., "model": ..., "kube": context or "in-cluster", "as": impersonated identity}.
        """
        return {
            "env": self.rca_env,
            "model": self.rca_model,
            "kube": self.kube_context or "in-cluster",
            "as": self.kube_impersonate or "(own identity)",
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """The process's settings, read once and then reused.

    Input:  none (environment variables and .env).
    Output: the Settings object. Tests call get_settings.cache_clear() to read it again.
    """
    return Settings()
