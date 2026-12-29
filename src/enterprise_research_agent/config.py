"""Application configuration with offline-first defaults and secret protection."""

import json
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from enterprise_research_agent.observability.pricing import parse_model_pricing_json
from enterprise_research_agent.security.budget_guard import MIN_SEQUENTIAL_STEPS

LLMProvider = Literal["mock", "anthropic", "openai", "ollama"]
WebSearchProvider = Literal["stub", "brave", "tavily"]
RetrieverBackend = Literal["memory", "pgvector"]
EmbeddingsProvider = Literal["hash", "openai", "local"]
AuditSinkBackend = Literal["none", "file", "sqlite"]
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
    embeddings_provider: EmbeddingsProvider = "hash"
    embeddings_model: str | None = None
    embeddings_dimensions: int | None = Field(default=None, ge=16, le=4096)
    rag_rrf_k: int = Field(default=60, ge=1, le=1000)
    rag_rerank_enabled: bool = False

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
    confluence_enabled: bool = True
    confluence_base_url: str | None = None
    confluence_api_token: SecretStr | None = None
    confluence_max_results: int = Field(default=5, ge=1, le=20)
    extra_tool_factories: Annotated[list[str], NoDecode] = Field(default_factory=list)
    router_fallback_enabled: bool = True
    conversation_max_turns: int = Field(default=5, ge=1, le=50)
    langsmith_project: str = "enterprise-research-agent"
    langsmith_tracing: bool = False
    otel_enabled: bool = False
    otel_service_name: str = "enterprise-research-agent"
    otel_exporter_otlp_endpoint: str | None = None
    metrics_auth_required: bool = False
    model_pricing_json: str | None = None
    audit_sink_backend: AuditSinkBackend = "none"
    audit_sink_path: str | None = None
    audit_retention_days: int = Field(default=90, ge=1, le=3_650)
    log_level: LogLevel = "INFO"

    # API security: CORS, per-tenant rate limiting, and request body cap
    cors_allowed_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)
    cors_allow_credentials: bool = True
    rate_limit_requests_per_window: int = Field(default=60, ge=1, le=100_000)
    rate_limit_window_seconds: int = Field(default=60, ge=1, le=3_600)
    max_request_body_bytes: int = Field(default=65_536, ge=256, le=10_485_760)
    max_document_upload_bytes: int = Field(default=5_242_880, ge=256, le=52_428_800)

    # Operational and safety guardrails
    max_agent_steps: int = Field(default=8, ge=1, le=50)
    max_tools_per_query: int = Field(default=4, ge=1, le=10)
    deep_research_max_rounds: int = Field(default=2, ge=1, le=5)
    max_tokens_budget: int = Field(default=16_000, ge=500, le=500_000)
    synthesis_max_tokens: int = Field(default=4096, ge=256, le=32_768)
    llm_timeout_seconds: float = Field(default=30.0, gt=0.0, le=300.0)
    llm_max_retries: int = Field(default=2, ge=0, le=5)
    tool_timeout_seconds: float = Field(default=15.0, gt=0.0, le=120.0)
    web_search_results: int = Field(default=5, ge=1, le=20)
    rag_top_k: int = Field(default=5, ge=1, le=20)
    run_retention_days: int = Field(default=30, ge=1, le=3_650)
    run_store_sqlite_path: str | None = None

    @field_validator(
        "llm_base_url",
        "embeddings_model",
        "embeddings_dimensions",
        "mcp_server_url",
        "confluence_base_url",
        "confluence_api_token",
        "otel_exporter_otlp_endpoint",
        "model_pricing_json",
        "audit_sink_path",
        "anthropic_api_key",
        "openai_api_key",
        "brave_search_api_key",
        "tavily_api_key",
        "database_url",
        "langsmith_api_key",
        "api_auth_keys",
        "api_key_hash_pepper",
        "api_jwt_secret",
        "run_store_sqlite_path",
        mode="before",
    )
    @classmethod
    def _empty_string_to_none(cls, value: object) -> object:
        """Treat blank environment variables (e.g. KEY=) as unset."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("cors_allowed_origins", "extra_tool_factories", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: object) -> object:
        """Accept blank strings, comma-separated origins, JSON arrays, or Python sequences."""
        if value is None:
            return []
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                try:
                    parsed = json.loads(stripped)
                except json.JSONDecodeError as exc:
                    raise ValueError("CORS_ALLOWED_ORIGINS JSON must be a valid array.") from exc
                if not isinstance(parsed, list):
                    raise ValueError("CORS_ALLOWED_ORIGINS JSON must be an array of origin URLs.")
                return [str(item).strip() for item in parsed if str(item).strip()]
            return [part.strip() for part in stripped.split(",") if part.strip()]
        if isinstance(value, (list, tuple, set)):
            return [str(item).strip() for item in value if str(item).strip()]
        return value

    @field_validator("mcp_server_url", mode="after")
    @classmethod
    def _validate_mcp_server_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned.startswith(("http://", "https://")):
            raise ValueError(
                f"Invalid MCP_SERVER_URL {value!r}: must start with 'http://' or 'https://'."
            )
        return cleaned

    @field_validator("cors_allowed_origins", mode="after")
    @classmethod
    def _validate_cors_origin_schemes(cls, origins: list[str]) -> list[str]:
        """Require explicit http(s) origin URLs (or wildcard when credentials are disabled)."""
        cleaned: list[str] = []
        for origin in origins:
            if origin == "*":
                cleaned.append(origin)
                continue
            if not origin.startswith(("http://", "https://")):
                raise ValueError(
                    f"Invalid CORS origin {origin!r}: must start with 'http://' or 'https://'."
                )
            cleaned.append(origin.rstrip("/"))
        return cleaned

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
        if self.embeddings_provider == "openai" and self.openai_api_key is None:
            raise ValueError("OPENAI_API_KEY is required when EMBEDDINGS_PROVIDER='openai'.")
        if self.model_pricing_json is not None:
            parse_model_pricing_json(self.model_pricing_json)
        if self.cors_allow_credentials and "*" in self.cors_allowed_origins:
            raise ValueError(
                "Wildcard '*' in CORS_ALLOWED_ORIGINS cannot be combined with "
                "CORS_ALLOW_CREDENTIALS=true."
            )
        if self.max_agent_steps < MIN_SEQUENTIAL_STEPS:
            raise ValueError(
                f"MAX_AGENT_STEPS must be at least {MIN_SEQUENTIAL_STEPS} to execute the "
                "sequential research stages (router, fuse_evidence, synthesize, "
                "validate_citations); parallel tool calls are bounded separately by "
                "MAX_TOOLS_PER_QUERY."
            )
        return self

    def public_summary(self) -> dict[str, object]:
        """Return a safe diagnostic snapshot with secrets reduced to boolean presence flags."""
        return {
            "llm_provider": self.llm_provider,
            "llm_model": self.llm_model,
            "web_search_provider": self.web_search_provider,
            "retriever_backend": self.retriever_backend,
            "embeddings_provider": self.embeddings_provider,
            "embeddings_model": self.embeddings_model,
            "embeddings_dimensions": self.embeddings_dimensions,
            "rag_rrf_k": self.rag_rrf_k,
            "rag_rerank_enabled": self.rag_rerank_enabled,
            "otel_enabled": self.otel_enabled,
            "otel_service_name": self.otel_service_name,
            "langsmith_tracing": self.langsmith_tracing,
            "metrics_auth_required": self.metrics_auth_required,
            "audit_sink_backend": self.audit_sink_backend,
            "audit_retention_days": self.audit_retention_days,
            "log_level": self.log_level,
            "max_agent_steps": self.max_agent_steps,
            "max_tools_per_query": self.max_tools_per_query,
            "deep_research_max_rounds": self.deep_research_max_rounds,
            "max_tokens_budget": self.max_tokens_budget,
            "synthesis_max_tokens": self.synthesis_max_tokens,
            "llm_timeout_seconds": self.llm_timeout_seconds,
            "llm_max_retries": self.llm_max_retries,
            "tool_timeout_seconds": self.tool_timeout_seconds,
            "rag_top_k": self.rag_top_k,
            "web_search_results": self.web_search_results,
            "confluence_enabled": self.confluence_enabled,
            "confluence_max_results": self.confluence_max_results,
            "mcp_backend": "remote" if self.mcp_server_url is not None else "in_process",
            "router_fallback_enabled": self.router_fallback_enabled,
            "conversation_max_turns": self.conversation_max_turns,
            "extra_tool_factories_count": len(self.extra_tool_factories),
            "run_retention_days": self.run_retention_days,
            "run_store_backend": "postgres" if self.database_url is not None else "sqlite",
            "cors_allowed_origins": list(self.cors_allowed_origins),
            "rate_limit_requests_per_window": self.rate_limit_requests_per_window,
            "rate_limit_window_seconds": self.rate_limit_window_seconds,
            "max_request_body_bytes": self.max_request_body_bytes,
            "max_document_upload_bytes": self.max_document_upload_bytes,
            "credentials_configured": {
                "anthropic_api_key": self.anthropic_api_key is not None,
                "openai_api_key": self.openai_api_key is not None,
                "brave_search_api_key": self.brave_search_api_key is not None,
                "tavily_api_key": self.tavily_api_key is not None,
                "confluence_api_token": self.confluence_api_token is not None,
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
