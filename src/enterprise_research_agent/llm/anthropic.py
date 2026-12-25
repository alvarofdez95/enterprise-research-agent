"""Anthropic Claude adapter implementing LLMClient via forced tool-use structured outputs."""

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


def _split_system_messages(
    messages: Sequence[LLMMessage],
) -> tuple[str | None, list[dict[str, str]]]:
    """Separate system instructions from user/assistant turns as required by Anthropic API."""
    system_parts: list[str] = []
    chat_messages: list[dict[str, str]] = []
    for msg in messages:
        if msg.role == "system":
            system_parts.append(msg.content)
        else:
            chat_messages.append({"role": msg.role, "content": msg.content})
    system_prompt = "\n\n".join(system_parts) if system_parts else None
    return system_prompt, chat_messages


class AnthropicLLM:
    """Async LLMClient adapter backed by Anthropic's Messages API."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = "claude-sonnet-4-6",
        client: Any | None = None,
        timeout_seconds: float = 30.0,
        max_retries: int = 2,
        backoff_base_seconds: float = 0.25,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.provider = "anthropic"
        self.model = model
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._backoff_base_seconds = backoff_base_seconds
        self._sleep_fn = sleep_fn
        if client is not None:
            self._client: Any = client
            return

        if not api_key:
            raise LLMConfigurationError("AnthropicLLM requires an API key.")

        try:
            import anthropic
        except ImportError as exc:
            raise LLMProviderDependencyError(
                "The 'anthropic' package is not installed. Run: uv sync --extra anthropic"
            ) from exc

        self._client = anthropic.AsyncAnthropic(api_key=api_key, max_retries=0)

    async def _create_message(self, kwargs: dict[str, Any]) -> Any:
        return await invoke_with_resilience(
            lambda: self._client.messages.create(**kwargs),
            provider=self.provider,
            timeout_seconds=self._timeout_seconds,
            max_retries=self._max_retries,
            backoff_base_seconds=self._backoff_base_seconds,
            sleep_fn=self._sleep_fn,
        )

    @staticmethod
    def _check_not_truncated(response: Any, *, max_tokens: int) -> None:
        if getattr(response, "stop_reason", None) == "max_tokens":
            raise LLMOutputTruncatedError(
                f"Anthropic response was truncated (stop_reason='max_tokens', "
                f"max_tokens={max_tokens}). Increase SYNTHESIS_MAX_TOKENS or max_tokens."
            )

    async def generate_text(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> TextResult:
        system_prompt, chat_messages = _split_system_messages(messages)
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": chat_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if system_prompt is not None:
            kwargs["system"] = system_prompt

        response = await self._create_message(kwargs)
        self._check_not_truncated(response, max_tokens=max_tokens)
        text_parts = [
            block.text for block in response.content if getattr(block, "type", None) == "text"
        ]
        usage = self._extract_usage(response)
        return TextResult(content="\n".join(text_parts).strip(), usage=usage)

    async def generate_structured(
        self,
        messages: Sequence[LLMMessage],
        schema: type[TModel],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> StructuredResult[TModel]:
        system_prompt, chat_messages = _split_system_messages(messages)
        tool_name = f"emit_{schema.__name__}"
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": chat_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "tools": [
                {
                    "name": tool_name,
                    "description": f"Return a structured {schema.__name__} object.",
                    "input_schema": schema.model_json_schema(),
                }
            ],
            "tool_choice": {"type": "tool", "name": tool_name},
        }
        if system_prompt is not None:
            kwargs["system"] = system_prompt

        response = await self._create_message(kwargs)
        self._check_not_truncated(response, max_tokens=max_tokens)
        tool_block = next(
            (
                block
                for block in response.content
                if getattr(block, "type", None) == "tool_use"
                and getattr(block, "name", None) == tool_name
            ),
            None,
        )
        if tool_block is None:
            raise LLMStructuredOutputError(
                f"Anthropic response did not invoke expected structured tool '{tool_name}'."
            )

        try:
            parsed = schema.model_validate(tool_block.input)
        except ValidationError as exc:
            raise LLMStructuredOutputError(
                f"Anthropic structured payload failed {schema.__name__} validation: {exc}"
            ) from exc

        usage = self._extract_usage(response)
        return StructuredResult[TModel](
            parsed=parsed,
            usage=usage,
            raw_text=parsed.model_dump_json(),
        )

    def _extract_usage(self, response: Any) -> LLMUsage:
        raw_usage = getattr(response, "usage", None)
        return LLMUsage(
            input_tokens=int(getattr(raw_usage, "input_tokens", 0) or 0),
            output_tokens=int(getattr(raw_usage, "output_tokens", 0) or 0),
            provider=self.provider,
            model=self.model,
        )
