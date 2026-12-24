"""Application configuration with offline-first defaults and secret protection."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LLMProvider = Literal["mock", "anthropic", "openai", "ollama"]
WebSearchProvider = Literal["stub", "brave", "tavily"]
RetrieverBackend = Literal["memory", "pgvector"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]


class Settings(BaseSettings):
    """Runtime settings loaded lazily from environment variables or a local .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Provider selection (safe offline defaults so local dev and CI work without external keys)
    llm_provider: LLMProvider = "mock"
    llm_model: str = "claude-sonnet-4-6"
    llm_base_url: str | None = None

    web_search_provider: WebSearchProvider = "stub"
    retriever_backend: RetrieverBackend = "memory"

    # Credentials (wrapped in SecretStr so values are masked in logs and reprs)
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    brave_search_api_key: SecretStr | None = None
    tavily_api_key: SecretStr | None = None
    database_url: SecretStr | None = None
    langsmith_api_key: SecretStr | None = None

    # API authentication (hashed API keys JSON and/or HS256 JWT signing secret)
    api_auth_keys: SecretStr | None = None
    api_key_hash_pepper: SecretStr | None = None
    api_jwt_secret: SecretStr | None = None
    api_jwt_issuer: str = "enterprise-research-agent"

    # External integrations & observability
    mcp_server_url: str | None = None
    langsmith_project: str = "enterprise-research-agent"
    log_level: LogLevel = "INFO"

    # Operational and safety guardrails
    max_agent_steps: int = Field(default=8, ge=1, le=50)
    max_tools_per_query: int = Field(default=4, ge=1, le=10)
    max_tokens_budget: int = Field(default=16_000, ge=500, le=500_000)
    web_search_results: int = Field(default=5, ge=1, le=20)
    rag_top_k: int = Field(default=5, ge=1, le=20)

    @field_validator(
        "llm_base_url",
        "mcp_server_url",
        "anthropic_api_key",
        "openai_api_key",
        "brave_search_api_key",
        "tavily_api_key",
        "database_url",
        "langsmith_api_key",
        "api_auth_keys",
        "api_key_hash_pepper",
        "api_jwt_secret",
        mode="before",
    )
    @classmethod
    def _empty_string_to_none(cls, value: object) -> object:
        """Treat blank environment variables (e.g. KEY=) as unset."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def _validate_provider_requirements(self) -> "Settings":
        """Ensure required credentials exist for whichever active providers are selected."""
        if self.llm_provider == "anthropic" and self.anthropic_api_key is None:
            raise ValueError("ANTHROPIC_API_KEY is required when LLM_PROVIDER='anthropic'.")
        if self.llm_provider == "openai" and self.openai_api_key is None:
            raise ValueError("OPENAI_API_KEY is required when LLM_PROVIDER='openai'.")
        if self.web_search_provider == "brave" and self.brave_search_api_key is None:
            raise ValueError("BRAVE_SEARCH_API_KEY is required when WEB_SEARCH_PROVIDER='brave'.")
        if self.web_search_provider == "tavily" and self.tavily_api_key is None:
            raise ValueError("TAVILY_API_KEY is required when WEB_SEARCH_PROVIDER='tavily'.")
        if self.retriever_backend == "pgvector" and self.database_url is None:
            raise ValueError("DATABASE_URL is required when RETRIEVER_BACKEND='pgvector'.")
        return self

    def public_summary(self) -> dict[str, object]:
        """Return a safe diagnostic snapshot with secrets reduced to boolean presence flags."""
        return {
            "llm_provider": self.llm_provider,
            "llm_model": self.llm_model,
            "web_search_provider": self.web_search_provider,
            "retriever_backend": self.retriever_backend,
            "log_level": self.log_level,
            "max_agent_steps": self.max_agent_steps,
            "max_tools_per_query": self.max_tools_per_query,
            "max_tokens_budget": self.max_tokens_budget,
            "rag_top_k": self.rag_top_k,
            "web_search_results": self.web_search_results,
            "credentials_configured": {
                "anthropic_api_key": self.anthropic_api_key is not None,
                "openai_api_key": self.openai_api_key is not None,
                "brave_search_api_key": self.brave_search_api_key is not None,
                "tavily_api_key": self.tavily_api_key is not None,
                "database_url": self.database_url is not None,
                "langsmith_api_key": self.langsmith_api_key is not None,
                "api_auth_keys": self.api_auth_keys is not None,
                "api_jwt_secret": self.api_jwt_secret is not None,
            },
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings instance loaded lazily on first call."""
    return Settings()
