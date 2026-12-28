"""RAG tool adapter exposing RAGRetriever through the ResearchTool protocol."""

import asyncio
from pathlib import Path

from enterprise_research_agent.rag.retriever import RAGRetriever
from enterprise_research_agent.schemas.research import Evidence, ToolName


class RAGResearchTool:
    """ResearchTool backed by a metadata-aware hybrid RAGRetriever."""

    name: ToolName = "rag"

    def __init__(
        self,
        *,
        retriever: RAGRetriever | None = None,
        top_k: int = 5,
        documents_dir: Path | None = None,
    ) -> None:
        self.retriever = retriever or RAGRetriever()
        self._top_k = top_k
        self._documents_dir = documents_dir
        self._ingested = False
        self._ingest_lock = asyncio.Lock()

    async def _ensure_ingested(self) -> None:
        if self._ingested or self._documents_dir is None:
            return
        async with self._ingest_lock:
            if not self._ingested:
                await self.retriever.ingest_directory(self._documents_dir)
                self._ingested = True

    async def ensure_initialized(self) -> None:
        """Ensure initial fixture ingestion has run when configured for lazy memory mode."""
        await self._ensure_ingested()

    async def run(self, query: str, *, tenant_id: str | None = None) -> list[Evidence]:
        await self._ensure_ingested()
        scored_chunks = await self.retriever.retrieve(
            query,
            top_k=self._top_k,
            tenant_id=tenant_id,
        )
        evidence_items: list[Evidence] = []
        for idx, scored in enumerate(scored_chunks, start=1):
            meta: dict[str, str | int | float | bool | None] = {
                **scored.chunk.metadata,
                "chunk_index": scored.chunk.chunk_index,
                "fusion_method": "rrf",
                "score": scored.score,
                "vector_score": scored.vector_score,
                "lexical_score": scored.lexical_score,
            }
            if scored.chunk.section is not None:
                meta["section"] = scored.chunk.section
            if scored.chunk.page is not None:
                meta["page"] = scored.chunk.page
            if scored.rerank_score is not None:
                meta["rerank_score"] = scored.rerank_score

            evidence_items.append(
                Evidence(
                    evidence_id=f"E{idx}",
                    source_type="rag",
                    title=scored.chunk.title,
                    content=scored.chunk.content,
                    origin_id=f"doc:{scored.chunk.chunk_id}",
                    trust_level=scored.chunk.trust_level,
                    tenant_id=scored.chunk.tenant_id,
                    data_subject_id=scored.chunk.data_subject_id,
                    metadata=meta,
                )
            )
        return evidence_items
