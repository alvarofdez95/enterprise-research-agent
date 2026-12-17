"""Structural Protocol defining the contract for all LLM backends."""

from collections.abc import Sequence
from typing import Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel

from enterprise_research_agent.schemas.llm import LLMMessage, StructuredResult, TextResult

TModel = TypeVar("TModel", bound=BaseModel)


@runtime_checkable
class LLMClient(Protocol):
    """Provider-agnostic async interface for text and structured LLM generation."""

    provider: str
    model: str

    async def generate_text(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> TextResult:
        """Generate a plain-text completion."""
        ...

    async def generate_structured(
        self,
        messages: Sequence[LLMMessage],
        schema: type[TModel],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> StructuredResult[TModel]:
        """Generate and validate a response against the given Pydantic schema."""
        ...
