"""Settings come from the environment, and secrets never print."""

import pytest

from kirana_rca.core.settings import Settings


def test_values_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PROMETHEUS_URL", "http://prometheus-server.observability")
    monkeypatch.setenv("KUBE_IMPERSONATE", "system:serviceaccount:rca:rca-reader")
    s = Settings(_env_file=None)  # type: ignore[call-arg]  # ignore any local .env in tests
    assert s.prometheus_url == "http://prometheus-server.observability"
    assert s.kube_impersonate == "system:serviceaccount:rca:rca-reader"


def test_secrets_are_masked_when_printed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://kirana_rca:s3cret@db:5432/kirana")
    monkeypatch.setenv("LANGSMITH_API_KEY", "lsv2-very-secret")
    s = Settings(_env_file=None)  # type: ignore[call-arg]
    printed = repr(s)
    assert "s3cret" not in printed and "lsv2-very-secret" not in printed
    assert s.database_url.get_secret_value().endswith("@db:5432/kirana")


def test_basic_auth_is_split_into_user_and_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OBSERVABILITY_BASIC_AUTH", "admin:pa:ss")
    assert Settings(_env_file=None).basic_auth() == ("admin", "pa:ss")  # type: ignore[call-arg]
    monkeypatch.delenv("OBSERVABILITY_BASIC_AUTH")
    assert Settings(_env_file=None).basic_auth() is None  # type: ignore[call-arg]


def test_an_invalid_value_fails_clearly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RCA_ENV", "production-ish")
    with pytest.raises(ValueError, match="rca_env"):
        Settings(_env_file=None)  # type: ignore[call-arg]
