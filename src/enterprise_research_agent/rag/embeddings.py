"""Embedding providers for deterministic offline retrieval, OpenAI, and optional local models."""

import asyncio
import hashlib
import math
import re
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from enterprise_research_agent.llm.errors import (
    LLMConfigurationError,
    LLMProviderDependencyError,
)

if TYPE_CHECKING:
    from enterprise_research_agent.config import Settings

_TOKEN_RE = re.compile(r"[a-z0-9áéíóúüñ]+")

DEFAULT_HASH_DIMENSIONS = 256
DEFAULT_OPENAI_EMBEDDING_MODEL = "text-embedding-3-small"
DEFAULT_OPENAI_DIMENSIONS = 1536
DEFAULT_LOCAL_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
DEFAULT_LOCAL_DIMENSIONS = 384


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

    def __init__(self, *, dimensions: int = DEFAULT_HASH_DIMENSIONS) -> None:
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
        model: str = DEFAULT_OPENAI_EMBEDDING_MODEL,
        dimensions: int = DEFAULT_OPENAI_DIMENSIONS,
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
        return [[float(v) for v in item.embedding] for item in response.data]


class LocalEmbeddings:
    """Optional local embedding provider backed by sentence-transformers (off-event-loop)."""

    def __init__(
        self,
        *,
        model_name: str = DEFAULT_LOCAL_EMBEDDING_MODEL,
        dimensions: int | None = None,
        model_instance: Any | None = None,
    ) -> None:
        self.model_name = model_name
        if model_instance is not None:
            self._model: Any = model_instance
        else:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                raise LLMProviderDependencyError(
                    "The 'sentence-transformers' package is not installed. "
                    "Install it with: uv pip install sentence-transformers"
                ) from exc
            self._model = SentenceTransformer(model_name)

        inferred_dim: int | None = None
        dim_getter = getattr(self._model, "get_sentence_embedding_dimension", None)
        if callable(dim_getter):
            raw_dim = dim_getter()
            if isinstance(raw_dim, int) and raw_dim >= 16:
                inferred_dim = raw_dim

        self.dimensions = dimensions or inferred_dim or DEFAULT_LOCAL_DIMENSIONS

    def _encode_sync(self, texts: list[str]) -> list[list[float]]:
        encoded = self._model.encode(texts, normalize_embeddings=True)
        vectors: list[list[float]] = []
        for row in encoded:
            raw_row = row.tolist() if hasattr(row, "tolist") else row
            vectors.append([float(v) for v in raw_row])
        return vectors

    async def embed_texts(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        return await asyncio.to_thread(self._encode_sync, list(texts))


def create_embedding_provider(settings: "Settings") -> EmbeddingProvider:
    """Instantiate the configured EmbeddingProvider from Settings (hash, openai, or local)."""
    provider = settings.embeddings_provider
    if provider == "hash":
        return HashEmbeddings(dimensions=settings.embeddings_dimensions or DEFAULT_HASH_DIMENSIONS)
    if provider == "openai":
        if settings.openai_api_key is None:
            raise LLMConfigurationError(
                "OPENAI_API_KEY is required when EMBEDDINGS_PROVIDER='openai'."
            )
        return OpenAIEmbeddings(
            api_key=settings.openai_api_key.get_secret_value(),
            model=settings.embeddings_model or DEFAULT_OPENAI_EMBEDDING_MODEL,
            dimensions=settings.embeddings_dimensions or DEFAULT_OPENAI_DIMENSIONS,
            base_url=settings.llm_base_url,
        )
    if provider == "local":
        return LocalEmbeddings(
            model_name=settings.embeddings_model or DEFAULT_LOCAL_EMBEDDING_MODEL,
            dimensions=settings.embeddings_dimensions,
        )
    raise ValueError(f"Unsupported embeddings_provider: {provider!r}")
