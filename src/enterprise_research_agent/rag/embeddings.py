"""Embedding providers for deterministic offline retrieval and optional OpenAI embeddings."""

import hashlib
import math
import re
from collections.abc import Sequence
from typing import Any, Protocol, runtime_checkable

from enterprise_research_agent.llm.errors import (
    LLMConfigurationError,
    LLMProviderDependencyError,
)

_TOKEN_RE = re.compile(r"[a-z0-9áéíóúüñ]+")


def tokenize(text: str) -> list[str]:
    """Extract lowercase alphanumeric tokens (supporting Spanish diacritics)."""
    return _TOKEN_RE.findall(text.lower())


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Async contract for generating fixed-dimension embeddings."""

    dimensions: int

    async def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed a batch of texts into float vectors."""
        ...


class HashEmbeddings:
    """Deterministic zero-dependency embeddings combining token and trigram feature hashing."""

    def __init__(self, *, dimensions: int = 256) -> None:
        if dimensions < 16:
            raise ValueError("dimensions must be at least 16.")
        self.dimensions = dimensions

    async def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._embed_one(text) for text in texts]

    def _embed_one(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        tokens = tokenize(text)
        if not tokens:
            return vector

        features: list[tuple[str, float]] = []
        for token in tokens:
            features.append((f"w:{token}", 1.0))
            if len(token) >= 4:
                for idx in range(len(token) - 2):
                    features.append((f"g:{token[idx : idx + 3]}", 0.35))

        for feature, weight in features:
            digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
            raw_int = int.from_bytes(digest, "little")
            bucket = raw_int % self.dimensions
            sign = 1.0 if ((raw_int >> 63) & 1) == 0 else -1.0
            vector[bucket] += sign * weight

        norm = math.sqrt(sum(v * v for v in vector))
        if norm == 0.0:
            return vector
        return [v / norm for v in vector]


class OpenAIEmbeddings:
    """Optional OpenAI embedding provider (requires `uv sync --extra openai`)."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str = "text-embedding-3-small",
        dimensions: int = 1536,
        base_url: str | None = None,
        client: Any | None = None,
    ) -> None:
        self.model = model
        self.dimensions = dimensions
        if client is not None:
            self._client: Any = client
            return

        if not api_key:
            raise LLMConfigurationError("OpenAIEmbeddings requires an API key.")

        try:
            import openai
        except ImportError as exc:
            raise LLMProviderDependencyError(
                "The 'openai' package is not installed. Run: uv sync --extra openai"
            ) from exc

        self._client = openai.AsyncOpenAI(api_key=api_key, base_url=base_url)

    async def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        response = await self._client.embeddings.create(model=self.model, input=list(texts))
        return [list(item.embedding) for item in response.data]
