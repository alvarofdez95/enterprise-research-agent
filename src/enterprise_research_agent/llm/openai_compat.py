"""OpenAI and OpenAI-compatible (e.g. Ollama, vLLM) adapter implementing LLMClient."""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from enterprise_research_agent.llm.errors import (
    LLMConfigurationError,
    LLMOutputTruncatedError,
    LLMProviderDependencyError,
    LLMStructuredOutputError,
)
from enterprise_research_agent.llm.resilience import invoke_with_resilience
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
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
        backoff_base_seconds: float = 0.25,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.provider = provider
        self.model = model
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._backoff_base_seconds = backoff_base_seconds
        self._sleep_fn = sleep_fn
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
        self._client = openai.AsyncOpenAI(
            api_key=effective_key,
            base_url=effective_base_url,
            max_retries=0,
        )

    async def _create_completion(self, kwargs: dict[str, Any]) -> Any:
        return await invoke_with_resilience(
            lambda: self._client.chat.completions.create(**kwargs),
            provider=self.provider,
            timeout_seconds=self._timeout_seconds,
            max_retries=self._max_retries,
            backoff_base_seconds=self._backoff_base_seconds,
            sleep_fn=self._sleep_fn,
        )

    def _check_not_truncated(self, choice: Any, *, max_tokens: int) -> None:
        finish_reason = getattr(choice, "finish_reason", None)
        if finish_reason in {"length", "max_tokens"}:
            raise LLMOutputTruncatedError(
                f"{self.provider} response was truncated (finish_reason='{finish_reason}', "
                f"max_tokens={max_tokens}). Increase SYNTHESIS_MAX_TOKENS or max_tokens."
            )

    async def generate_text(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> TextResult:
        payload_messages = [{"role": msg.role, "content": msg.content} for msg in messages]
        response = await self._create_completion(
            {
                "model": self.model,
                "messages": payload_messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
        )
        choice = response.choices[0]
        self._check_not_truncated(choice, max_tokens=max_tokens)
        content = choice.message.content or ""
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
        response = await self._create_completion(
            {
                "model": self.model,
                "messages": payload_messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {
                        "name": schema.__name__,
                        "schema": schema.model_json_schema(),
                    },
                },
            }
        )
        choice = response.choices[0]
        self._check_not_truncated(choice, max_tokens=max_tokens)
        raw_content = choice.message.content or ""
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
