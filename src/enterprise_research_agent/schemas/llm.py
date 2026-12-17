"""Typed message and response envelopes for provider-agnostic LLM calls."""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

MessageRole = Literal["system", "user", "assistant"]


class LLMMessage(BaseModel):
    """Single chat message sent to an LLM provider."""

    role: MessageRole
    content: str = Field(min_length=1)

    @field_validator("content")
    @classmethod
    def _strip_non_empty(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Message content cannot be blank.")
        return stripped


class LLMUsage(BaseModel):
    """Token consumption metadata returned by every LLM invocation."""

    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    provider: str = "mock"
    model: str = "mock"

    @property
    def total_tokens(self) -> int:
        """Total tokens consumed by the request."""
        return self.input_tokens + self.output_tokens


class TextResult(BaseModel):
    """Plain-text response from an LLM with usage accounting."""

    content: str
    usage: LLMUsage


class StructuredResult[TModel: BaseModel](BaseModel):
    """Schema-validated structured response from an LLM with usage accounting."""

    parsed: TModel
    usage: LLMUsage
    raw_text: str | None = None
