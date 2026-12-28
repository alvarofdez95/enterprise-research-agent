"""RAG recall@k evaluation tests for default hash embeddings and optional real embeddings."""

import os

import pytest
from pydantic import SecretStr

from enterprise_research_agent.config import Settings
from enterprise_research_agent.evaluation import evaluate_dataset, load_eval_cases


async def test_rag_retrieval_eval_recall_at_k_with_hash_rrf_and_reranking() -> None:
    """Offline gate: measure RAG recall@k across rag_retrieval eval cases with RRF + reranking."""
    rag_cases = [case for case in load_eval_cases() if case.category == "rag_retrieval"]
    assert len(rag_cases) >= 6

    baseline_summary = await evaluate_dataset(
        rag_cases,
        settings=Settings(embeddings_provider="hash", rag_rerank_enabled=False),
    )
    assert baseline_summary.embeddings_provider == "hash"
    assert baseline_summary.rerank_enabled is False
    assert baseline_summary.mean_rag_recall_at_k is not None
    assert baseline_summary.mean_rag_recall_at_k >= 0.95

    reranked_summary = await evaluate_dataset(
        rag_cases,
        settings=Settings(embeddings_provider="hash", rag_rerank_enabled=True),
    )
    assert reranked_summary.rerank_enabled is True
    assert reranked_summary.mean_rag_recall_at_k is not None
    assert reranked_summary.mean_rag_recall_at_k >= 0.95


@pytest.mark.real_embeddings
@pytest.mark.skipif(
    not os.environ.get("OPENAI_API_KEY") or os.environ.get("RUN_REAL_EMBEDDINGS_EVAL") != "1",
    reason="Optional real-embeddings eval requires OPENAI_API_KEY and RUN_REAL_EMBEDDINGS_EVAL=1",
)
async def test_rag_retrieval_eval_recall_at_k_with_real_openai_embeddings() -> None:
    """Optional benchmark measuring RAG recall@k with live OpenAI embeddings + RRF."""
    rag_cases = [case for case in load_eval_cases() if case.category == "rag_retrieval"]
    api_key = os.environ["OPENAI_API_KEY"]

    summary = await evaluate_dataset(
        rag_cases,
        settings=Settings(
            embeddings_provider="openai",
            openai_api_key=SecretStr(api_key),
            rag_rerank_enabled=True,
        ),
    )
    assert summary.embeddings_provider == "openai"
    assert summary.mean_rag_recall_at_k is not None
    assert summary.mean_rag_recall_at_k >= 0.95
