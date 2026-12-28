"""Optional rerankers refining Reciprocal Rank Fusion (RRF) retrieval candidates."""

import asyncio
from collections.abc import Sequence
from typing import Any, Protocol, runtime_checkable

from enterprise_research_agent.llm.errors import LLMProviderDependencyError
from enterprise_research_agent.rag.embeddings import tokenize
from enterprise_research_agent.rag.models import ScoredChunk


@runtime_checkable
class ChunkReranker(Protocol):
    """Async contract for reranking candidate chunks after hybrid RRF retrieval."""

    async def rerank(
        self,
        query: str,
        candidates: Sequence[ScoredChunk],
        *,
        top_k: int,
    ) -> list[ScoredChunk]:
        """Score and re-order candidate chunks, returning at most top_k items."""
        ...


class TokenOverlapReranker:
    """Deterministic zero-dependency reranker emphasizing phrase, heading, and token coverage."""

    def __init__(self, *, rrf_blend_weight: float = 0.35) -> None:
        if not 0.0 <= rrf_blend_weight <= 1.0:
            raise ValueError("rrf_blend_weight must be between 0.0 and 1.0.")
        self._rrf_blend_weight = rrf_blend_weight

    async def rerank(
        self,
        query: str,
        candidates: Sequence[ScoredChunk],
        *,
        top_k: int,
    ) -> list[ScoredChunk]:
        if not candidates or top_k <= 0:
            return []

        query_tokens = list(dict.fromkeys(tokenize(query)))
        query_lower = " ".join(query_tokens)
        bigrams = {
            f"{query_tokens[i]} {query_tokens[i + 1]}" for i in range(max(0, len(query_tokens) - 1))
        }
        max_rrf = max((item.score for item in candidates), default=0.0) or 1.0

        reranked: list[ScoredChunk] = []
        for item in candidates:
            chunk = item.chunk
            heading_text = f"{chunk.title} {chunk.section or ''}"
            full_text = f"{heading_text} {chunk.content}"

            full_tokens = set(tokenize(full_text))
            heading_tokens = set(tokenize(heading_text))

            if query_tokens:
                coverage = sum(1 for tok in query_tokens if tok in full_tokens) / len(query_tokens)
                heading_coverage = sum(1 for tok in query_tokens if tok in heading_tokens) / len(
                    query_tokens
                )
            else:
                coverage = 0.0
                heading_coverage = 0.0

            normalized_full = " ".join(tokenize(full_text))
            exact_phrase_bonus = (
                1.0 if len(query_tokens) >= 2 and query_lower in normalized_full else 0.0
            )
            if bigrams:
                bigram_hits = sum(1 for bg in bigrams if bg in normalized_full) / len(bigrams)
            else:
                bigram_hits = 0.0

            relevance_signal = (
                0.50 * coverage
                + 0.25 * heading_coverage
                + 0.15 * bigram_hits
                + 0.10 * exact_phrase_bonus
            )
            normalized_rrf = item.score / max_rrf
            blended = (
                1.0 - self._rrf_blend_weight
            ) * relevance_signal + self._rrf_blend_weight * normalized_rrf

            reranked.append(
                item.model_copy(
                    update={
                        "score": round(blended, 6),
                        "rerank_score": round(relevance_signal, 6),
                    }
                )
            )

        reranked.sort(key=lambda entry: (-entry.score, entry.chunk.chunk_id))
        return reranked[:top_k]


class CrossEncoderReranker:
    """Optional neural cross-encoder reranker backed by sentence-transformers."""

    def __init__(
        self,
        *,
        model_name: str = "cross-encoder/ms-marco-MiniLM-L-6-v2",
        model_instance: Any | None = None,
    ) -> None:
        self.model_name = model_name
        if model_instance is not None:
            self._model: Any = model_instance
            return

        try:
            from sentence_transformers import CrossEncoder
        except ImportError as exc:
            raise LLMProviderDependencyError(
                "The 'sentence-transformers' package is not installed. "
                "Install it with: uv pip install sentence-transformers"
            ) from exc

        self._model = CrossEncoder(model_name)

    def _predict_sync(self, pairs: list[tuple[str, str]]) -> list[float]:
        raw_scores = self._model.predict(pairs)
        scores_seq = raw_scores.tolist() if hasattr(raw_scores, "tolist") else raw_scores
        return [float(val) for val in scores_seq]

    async def rerank(
        self,
        query: str,
        candidates: Sequence[ScoredChunk],
        *,
        top_k: int,
    ) -> list[ScoredChunk]:
        if not candidates or top_k <= 0:
            return []

        pairs = [
            (
                query,
                f"{item.chunk.title} {item.chunk.section or ''}\n{item.chunk.content}".strip(),
            )
            for item in candidates
        ]
        scores = await asyncio.to_thread(self._predict_sync, pairs)
        reranked = [
            item.model_copy(
                update={
                    "score": round(score, 6),
                    "rerank_score": round(score, 6),
                }
            )
            for item, score in zip(candidates, scores, strict=True)
        ]
        reranked.sort(key=lambda entry: (-entry.score, entry.chunk.chunk_id))
        return reranked[:top_k]
