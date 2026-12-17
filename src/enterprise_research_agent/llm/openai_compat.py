"""OpenAI and OpenAI-compatible (e.g. Ollama, vLLM) adapter implementing LLMClient."""

from collections.abc import Sequence
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from enterprise_research_agent.llm.errors import (
    LLMConfigurationError,
    LLMProviderDependencyError,
    LLMStructuredOutputError,
)
from enterprise_research_agent.schemas.llm import LLMMessage, LLMUsage, StructuredResult, TextResult

TModel = TypeVar("TModel", bound=BaseModel)


class OpenAICompatibleLLM:
    """Async LLMClient adapter supporting OpenAI and OpenAI-compatible endpoints (Ollama/vLLM)."""

    def __init__(
        self,
        *,
        provider: str = "openai",
        api_key: str | None = None,
        model: str = "gpt-4o-mini",
        base_url: str | None = None,
        client: Any | None = None,
    ) -> None:
        self.provider = provider
        self.model = model
        if client is not None:
            self._client: Any = client
            return

        effective_key = api_key or ("ollama" if provider == "ollama" else None)
        if not effective_key:
            raise LLMConfigurationError(f"OpenAICompatibleLLM ({provider}) requires an API key.")

        try:
            import openai
        except ImportError as exc:
            raise LLMProviderDependencyError(
                "The 'openai' package is not installed. Run: uv sync --extra openai"
            ) from exc

        effective_base_url = base_url or (
            "http://localhost:11434/v1" if provider == "ollama" else None
        )
        self._client = openai.AsyncOpenAI(api_key=effective_key, base_url=effective_base_url)

    async def generate_text(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> TextResult:
        payload_messages = [{"role": msg.role, "content": msg.content} for msg in messages]
        response = await self._client.chat.completions.create(
            model=self.model,
            messages=payload_messages,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        content = response.choices[0].message.content or ""
        return TextResult(content=content.strip(), usage=self._extract_usage(response))

    async def generate_structured(
        self,
        messages: Sequence[LLMMessage],
        schema: type[TModel],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> StructuredResult[TModel]:
        payload_messages = [{"role": msg.role, "content": msg.content} for msg in messages]
        response = await self._client.chat.completions.create(
            model=self.model,
            messages=payload_messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": schema.__name__,
                    "schema": schema.model_json_schema(),
                },
            },
        )
        raw_content = response.choices[0].message.content or ""
        try:
            parsed = schema.model_validate_json(raw_content)
        except ValidationError as exc:
            raise LLMStructuredOutputError(
                f"OpenAI-compatible payload failed {schema.__name__} validation: {exc}"
            ) from exc

        return StructuredResult[TModel](
            parsed=parsed,
            usage=self._extract_usage(response),
            raw_text=raw_content,
        )

    def _extract_usage(self, response: Any) -> LLMUsage:
        raw_usage = getattr(response, "usage", None)
        return LLMUsage(
            input_tokens=int(getattr(raw_usage, "prompt_tokens", 0) or 0),
            output_tokens=int(getattr(raw_usage, "completion_tokens", 0) or 0),
            provider=self.provider,
            model=self.model,
        )
