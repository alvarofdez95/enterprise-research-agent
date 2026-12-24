"""Unit tests for application settings and secret handling."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from enterprise_research_agent.config import Settings, get_settings

ENV_KEYS = (
    "LLM_PROVIDER",
    "LLM_MODEL",
    "LLM_BASE_URL",
    "WEB_SEARCH_PROVIDER",
    "RETRIEVER_BACKEND",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "BRAVE_SEARCH_API_KEY",
    "TAVILY_API_KEY",
    "DATABASE_URL",
    "LANGSMITH_API_KEY",
    "API_AUTH_KEYS",
    "API_KEY_HASH_PEPPER",
    "API_JWT_SECRET",
    "MCP_SERVER_URL",
    "MAX_AGENT_STEPS",
    "MAX_TOKENS_BUDGET",
)


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Isolate settings tests from host env vars and any local .env file."""
    monkeypatch.chdir(tmp_path)
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    get_settings.cache_clear()


def test_default_offline_settings_load_without_env() -> None:
    settings = Settings()

    assert settings.llm_provider == "mock"
    assert settings.web_search_provider == "stub"
    assert settings.retriever_backend == "memory"
    assert settings.anthropic_api_key is None
    assert settings.database_url is None
    assert settings.max_agent_steps == 8
    assert settings.max_tokens_budget == 16_000


def test_empty_env_strings_are_treated_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "   ")
    monkeypatch.setenv("DATABASE_URL", "")

    settings = Settings()

    assert settings.anthropic_api_key is None
    assert settings.database_url is None


def test_secrets_are_masked_in_repr_and_public_summary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret_key = "sk-ant-super-secret-value-123"
    db_secret = "postgresql://user:supersecretpass@localhost:5432/db"
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", secret_key)
    monkeypatch.setenv("RETRIEVER_BACKEND", "pgvector")
    monkeypatch.setenv("DATABASE_URL", db_secret)

    settings = Settings()
    summary = settings.public_summary()

    assert secret_key not in repr(settings)
    assert db_secret not in repr(settings)
    assert secret_key not in str(summary)
    assert db_secret not in str(summary)
    assert summary["credentials_configured"] == {
        "anthropic_api_key": True,
        "openai_api_key": False,
        "brave_search_api_key": False,
        "tavily_api_key": False,
        "database_url": True,
        "langsmith_api_key": False,
        "api_auth_keys": False,
        "api_jwt_secret": False,
    }


def test_auth_secrets_are_masked_in_repr_and_public_summary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw_keys_json = '[{"key_id":"acme-1","key":"era_test_secret_key","tenant_id":"acme"}]'
    jwt_secret = "jwt-signing-secret-do-not-leak"
    monkeypatch.setenv("API_AUTH_KEYS", raw_keys_json)
    monkeypatch.setenv("API_JWT_SECRET", jwt_secret)

    settings = Settings()
    summary = settings.public_summary()

    assert "era_test_secret_key" not in repr(settings)
    assert jwt_secret not in repr(settings)
    assert "era_test_secret_key" not in str(summary)
    assert jwt_secret not in str(summary)
    creds = summary["credentials_configured"]
    assert isinstance(creds, dict)
    assert creds["api_auth_keys"] is True
    assert creds["api_jwt_secret"] is True


@pytest.mark.parametrize(
    ("env_var", "env_value", "expected_message"),
    [
        ("LLM_PROVIDER", "anthropic", "ANTHROPIC_API_KEY"),
        ("LLM_PROVIDER", "openai", "OPENAI_API_KEY"),
        ("WEB_SEARCH_PROVIDER", "brave", "BRAVE_SEARCH_API_KEY"),
        ("WEB_SEARCH_PROVIDER", "tavily", "TAVILY_API_KEY"),
        ("RETRIEVER_BACKEND", "pgvector", "DATABASE_URL"),
    ],
)
def test_active_provider_requires_matching_credential(
    monkeypatch: pytest.MonkeyPatch,
    env_var: str,
    env_value: str,
    expected_message: str,
) -> None:
    monkeypatch.setenv(env_var, env_value)

    with pytest.raises(ValidationError, match=expected_message):
        Settings()


def test_operational_guardrail_bounds() -> None:
    with pytest.raises(ValidationError):
        Settings(max_agent_steps=0)

    with pytest.raises(ValidationError):
        Settings(max_tokens_budget=100)


def test_get_settings_is_cached_and_resettable(monkeypatch: pytest.MonkeyPatch) -> None:
    first = get_settings()
    second = get_settings()
    assert first is second

    monkeypatch.setenv("MAX_AGENT_STEPS", "12")
    assert get_settings().max_agent_steps == 8

    get_settings.cache_clear()
    assert get_settings().max_agent_steps == 12
