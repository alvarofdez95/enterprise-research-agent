"""Unit tests for application settings and secret handling."""

import json
import re
import tomllib
from pathlib import Path

import pytest
from pydantic import ValidationError

from enterprise_research_agent import __version__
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
    "CORS_ALLOWED_ORIGINS",
    "CORS_ALLOW_CREDENTIALS",
    "RATE_LIMIT_REQUESTS_PER_WINDOW",
    "RATE_LIMIT_WINDOW_SECONDS",
    "MAX_REQUEST_BODY_BYTES",
    "MCP_SERVER_URL",
    "MAX_AGENT_STEPS",
    "MAX_TOOLS_PER_QUERY",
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
        "confluence_api_token": False,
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

    with pytest.raises(ValidationError, match="MAX_AGENT_STEPS must be at least 4"):
        Settings(max_agent_steps=3)

    with pytest.raises(ValidationError):
        Settings(max_tokens_budget=100)

    with pytest.raises(ValidationError):
        Settings(rate_limit_requests_per_window=0)

    with pytest.raises(ValidationError):
        Settings(max_request_body_bytes=64)


def test_max_tools_per_query_six_is_valid_without_raising_max_agent_steps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MAX_TOOLS_PER_QUERY", "6")

    settings = Settings()

    assert settings.max_tools_per_query == 6
    assert settings.max_agent_steps == 8

    tight = Settings(max_tools_per_query=6, max_agent_steps=4)
    assert tight.max_tools_per_query == 6
    assert tight.max_agent_steps == 4


def test_cors_origins_parsing_and_wildcard_credential_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "http://localhost:5173, https://app.example.com/")
    csv_settings = Settings()
    assert csv_settings.cors_allowed_origins == [
        "http://localhost:5173",
        "https://app.example.com",
    ]

    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", '["https://console.example.com"]')
    json_settings = Settings()
    assert json_settings.cors_allowed_origins == ["https://console.example.com"]

    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "")
    assert Settings().cors_allowed_origins == []

    # Wildcard '*' MUST be rejected when credentials are enabled.
    with pytest.raises(ValidationError, match="Wildcard"):
        Settings(cors_allowed_origins=["*"], cors_allow_credentials=True)

    # Wildcard '*' is only permitted when credentials are explicitly disabled.
    no_creds = Settings(cors_allowed_origins=["*"], cors_allow_credentials=False)
    assert no_creds.cors_allowed_origins == ["*"]

    # Non-HTTP(S) schemes are rejected.
    with pytest.raises(ValidationError, match="http://"):
        Settings(cors_allowed_origins=["ftp://invalid.example"])


def test_get_settings_is_cached_and_resettable(monkeypatch: pytest.MonkeyPatch) -> None:
    first = get_settings()
    second = get_settings()
    assert first is second

    monkeypatch.setenv("MAX_AGENT_STEPS", "12")
    assert get_settings().max_agent_steps == 8

    get_settings.cache_clear()
    assert get_settings().max_agent_steps == 12


def test_mcp_server_url_validation_and_public_summary(monkeypatch: pytest.MonkeyPatch) -> None:
    assert Settings().public_summary()["mcp_backend"] == "in_process"

    monkeypatch.setenv("MCP_SERVER_URL", "   ")
    assert Settings().mcp_server_url is None
    assert Settings().public_summary()["mcp_backend"] == "in_process"

    remote = Settings(mcp_server_url="https://mcp.internal.example/mcp")
    assert remote.mcp_server_url == "https://mcp.internal.example/mcp"
    assert remote.public_summary()["mcp_backend"] == "remote"

    with pytest.raises(ValidationError, match="http://"):
        Settings(mcp_server_url="ftp://mcp.internal.example/mcp")


def test_no_orphan_settings_and_env_example_parity() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    src_root = repo_root / "src" / "enterprise_research_agent"
    source_corpus = "\n".join(
        path.read_text(encoding="utf-8")
        for path in src_root.rglob("*.py")
        if path.name != "config.py"
    )

    orphan_fields = sorted(field for field in Settings.model_fields if field not in source_corpus)
    assert orphan_fields == []

    env_example_text = (repo_root / ".env.example").read_text(encoding="utf-8")
    documented_keys = set(
        re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", env_example_text, flags=re.MULTILINE)
    )
    expected_keys = {field.upper() for field in Settings.model_fields}
    missing_from_env_example = sorted(expected_keys - documented_keys)
    assert missing_from_env_example == []


def test_readme_documents_all_settings_and_env_example_keys() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    readme_text = (repo_root / "README.md").read_text(encoding="utf-8")
    env_example_text = (repo_root / ".env.example").read_text(encoding="utf-8")

    env_keys = set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", env_example_text, flags=re.MULTILINE))
    expected_keys = env_keys | {field.upper() for field in Settings.model_fields}

    missing_in_readme = sorted(key for key in expected_keys if f"`{key}`" not in readme_text)
    assert missing_in_readme == []


def test_release_version_and_docs_consistency() -> None:
    repo_root = Path(__file__).resolve().parents[2]

    pyproject_data = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject_data["project"]["version"] == __version__

    frontend_pkg = json.loads((repo_root / "frontend" / "package.json").read_text(encoding="utf-8"))
    assert frontend_pkg["version"] == __version__

    openapi_schema = json.loads(
        (repo_root / "frontend" / "openapi.json").read_text(encoding="utf-8")
    )
    assert openapi_schema["info"]["version"] == __version__

    for rel_path in (
        "docs/ARCHITECTURE.md",
        "docs/SECURITY.md",
        "docs/CONTRIBUTING.md",
        "CHANGELOG.md",
    ):
        doc_path = repo_root / rel_path
        assert doc_path.is_file(), f"Missing required release doc: {rel_path}"

    changelog_text = (repo_root / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## [{__version__}]" in changelog_text
