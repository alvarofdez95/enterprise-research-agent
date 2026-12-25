"""Factory creating the configured LLMClient backend from application settings."""

from enterprise_research_agent.config import Settings, get_settings
from enterprise_research_agent.llm.anthropic import AnthropicLLM
from enterprise_research_agent.llm.errors import LLMConfigurationError
from enterprise_research_agent.llm.mock import MockLLM
from enterprise_research_agent.llm.openai_compat import OpenAICompatibleLLM
from enterprise_research_agent.llm.protocol import LLMClient


def create_llm_client(settings: Settings | None = None) -> LLMClient:
    """Instantiate the LLMClient configured in Settings."""
    active = settings or get_settings()

    if active.llm_provider == "mock":
        return MockLLM(model=active.llm_model)

    if active.llm_provider == "anthropic":
        if active.anthropic_api_key is None:
            raise LLMConfigurationError("ANTHROPIC_API_KEY is missing.")
        return AnthropicLLM(
            api_key=active.anthropic_api_key.get_secret_value(),
            model=active.llm_model,
            timeout_seconds=active.llm_timeout_seconds,
            max_retries=active.llm_max_retries,
        )

    if active.llm_provider == "openai":
        if active.openai_api_key is None:
            raise LLMConfigurationError("OPENAI_API_KEY is missing.")
        return OpenAICompatibleLLM(
            provider="openai",
            api_key=active.openai_api_key.get_secret_value(),
            model=active.llm_model,
            base_url=active.llm_base_url,
            timeout_seconds=active.llm_timeout_seconds,
            max_retries=active.llm_max_retries,
        )

    if active.llm_provider == "ollama":
        return OpenAICompatibleLLM(
            provider="ollama",
            model=active.llm_model,
            base_url=active.llm_base_url,
            timeout_seconds=active.llm_timeout_seconds,
            max_retries=active.llm_max_retries,
        )

    raise LLMConfigurationError(f"Unsupported llm_provider: {active.llm_provider!r}")
