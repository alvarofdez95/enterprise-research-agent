"""Vector store backends with multi-tenant isolation and verifiable GDPR Art. 17 erasure."""

import json
import math
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any, Protocol, cast, runtime_checkable

from enterprise_research_agent.rag.embeddings import tokenize
from enterprise_research_agent.rag.models import (
    DocumentChunk,
    DocumentSummary,
    ErasureRecord,
    ScoredChunk,
)
from enterprise_research_agent.schemas.research import SourceTrustLevel


@runtime_checkable
class VectorStore(Protocol):
    """Async contract for metadata-aware vector stores supporting GDPR erasure."""

    async def upsert(
        self,
        chunks: Sequence[DocumentChunk],
        vectors: Sequence[Sequence[float]],
    ) -> int:
        """Insert or replace chunks paired with their embeddings."""
        ...

    async def search(
        self,
        query_text: str,
        query_vector: Sequence[float],
        *,
        top_k: int = 5,
        tenant_id: str | None = None,
    ) -> list[ScoredChunk]:
        """Return top-k tenant-visible chunks ranked by hybrid relevance."""
        ...

    async def erase_by_data_subject(
        self,
        data_subject_id: str,
        *,
        tenant_id: str | None = None,
    ) -> ErasureRecord:
        """Physically delete vectors for a data subject, compact index, and verify absence."""
        ...

    async def count_chunks(self) -> int:
        """Return total indexed chunks currently stored in the backend."""
        ...

    async def clear(self) -> int:
        """Delete all stored chunks and vectors, returning the number removed."""
        ...

    async def list_documents(
        self,
        *,
        tenant_id: str | None = None,
        include_all_tenants: bool = False,
        data_subject_id: str | None = None,
    ) -> list[DocumentSummary]:
        """List distinct indexed documents visible to the authorized tenant."""
        ...

    async def delete_document(
        self,
        doc_id: str,
        *,
        tenant_id: str | None = None,
        include_all_tenants: bool = False,
    ) -> list[str]:
        """Delete all chunks for doc_id belonging to the authorized tenant and return chunk IDs."""
        ...


DEFAULT_RRF_K = 60


def _cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    if len(vec_a) != len(vec_b) or not vec_a:
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b, strict=True))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _chunk_searchable_text(chunk: DocumentChunk) -> str:
    if chunk.section:
        return f"{chunk.title} {chunk.section} {chunk.content}"
    return f"{chunk.title} {chunk.content}"


def reciprocal_rank_fusion(
    chunks: Sequence[DocumentChunk],
    *,
    vector_scores: dict[str, float],
    lexical_scores: dict[str, float],
    rrf_k: int = DEFAULT_RRF_K,
) -> list[ScoredChunk]:
    """Fuse dense vector and lexical rankings via Reciprocal Rank Fusion: sum(1 / (k + rank))."""
    if rrf_k < 1:
        raise ValueError("rrf_k must be at least 1.")
    if not chunks:
        return []

    vector_ranked = sorted(
        (c.chunk_id for c in chunks if vector_scores.get(c.chunk_id, 0.0) > 0.0),
        key=lambda cid: (-vector_scores.get(cid, 0.0), cid),
    )
    lexical_ranked = sorted(
        (c.chunk_id for c in chunks if lexical_scores.get(c.chunk_id, 0.0) > 0.0),
        key=lambda cid: (-lexical_scores.get(cid, 0.0), cid),
    )

    vector_ranks = {cid: rank for rank, cid in enumerate(vector_ranked, start=1)}
    lexical_ranks = {cid: rank for rank, cid in enumerate(lexical_ranked, start=1)}

    fused: list[ScoredChunk] = []
    for chunk in chunks:
        cid = chunk.chunk_id
        v_score = max(0.0, vector_scores.get(cid, 0.0))
        l_score = max(0.0, lexical_scores.get(cid, 0.0))
        rrf_score = 0.0
        if cid in vector_ranks:
            rrf_score += 1.0 / (rrf_k + vector_ranks[cid])
        if cid in lexical_ranks:
            rrf_score += 1.0 / (rrf_k + lexical_ranks[cid])

        fused.append(
            ScoredChunk(
                chunk=chunk,
                score=round(rrf_score, 6),
                vector_score=round(v_score, 6),
                lexical_score=round(l_score, 6),
            )
        )

    fused.sort(
        key=lambda item: (-item.score, -item.vector_score, -item.lexical_score, item.chunk.chunk_id)
    )
    return fused


def _is_tenant_visible(chunk: DocumentChunk, tenant_id: str | None) -> bool:
    """Enforce multi-tenant isolation: shared docs (None) + exact tenant match only."""
    if chunk.tenant_id is None:
        return True
    return tenant_id is not None and chunk.tenant_id == tenant_id


class InMemoryHybridStore:
    """In-memory hybrid store combining dense cosine + IDF lexical rankings via RRF."""

    def __init__(self, *, rrf_k: int = DEFAULT_RRF_K) -> None:
        if rrf_k < 1:
            raise ValueError("rrf_k must be at least 1.")
        self._rrf_k = rrf_k
        self._chunks: dict[str, DocumentChunk] = {}
        self._vectors: dict[str, list[float]] = {}
        self._inverted_index: dict[str, set[str]] = {}
        self.erasure_audit_log: list[ErasureRecord] = []

    @property
    def chunk_count(self) -> int:
        return len(self._chunks)

    async def count_chunks(self) -> int:
        """Return the number of chunks currently indexed in memory."""
        return len(self._chunks)

    async def clear(self) -> int:
        """Remove all chunks, vectors, and inverted index entries from memory."""
        removed = len(self._chunks)
        self._chunks.clear()
        self._vectors.clear()
        self._inverted_index.clear()
        return removed

    async def upsert(
        self,
        chunks: Sequence[DocumentChunk],
        vectors: Sequence[Sequence[float]],
    ) -> int:
        if len(chunks) != len(vectors):
            raise ValueError("chunks and vectors must have the same length.")

        for chunk, vec in zip(chunks, vectors, strict=True):
            self._chunks[chunk.chunk_id] = chunk
            self._vectors[chunk.chunk_id] = list(vec)

        self._rebuild_inverted_index()
        return len(chunks)

    async def search(
        self,
        query_text: str,
        query_vector: Sequence[float],
        *,
        top_k: int = 5,
        tenant_id: str | None = None,
    ) -> list[ScoredChunk]:
        visible_chunks = [
            chunk for chunk in self._chunks.values() if _is_tenant_visible(chunk, tenant_id)
        ]
        if not visible_chunks:
            return []

        query_tokens = list(dict.fromkeys(tokenize(query_text)))
        total_docs = max(1, len(visible_chunks))
        visible_ids = {c.chunk_id for c in visible_chunks}

        idf: dict[str, float] = {}
        for tok in query_tokens:
            matching = len(self._inverted_index.get(tok, set()) & visible_ids)
            idf[tok] = math.log((total_docs + 1) / (matching + 1)) + 1.0
        max_idf_sum = sum(idf.values()) or 1.0

        vector_scores: dict[str, float] = {}
        lexical_scores: dict[str, float] = {}
        for chunk in visible_chunks:
            vec = self._vectors[chunk.chunk_id]
            raw_cos = _cosine_similarity(query_vector, vec)
            vector_scores[chunk.chunk_id] = max(0.0, raw_cos)

            chunk_tokens = set(tokenize(_chunk_searchable_text(chunk)))
            lexical_scores[chunk.chunk_id] = (
                sum(idf[tok] for tok in query_tokens if tok in chunk_tokens) / max_idf_sum
                if query_tokens
                else 0.0
            )

        fused = reciprocal_rank_fusion(
            visible_chunks,
            vector_scores=vector_scores,
            lexical_scores=lexical_scores,
            rrf_k=self._rrf_k,
        )
        return fused[:top_k]

    async def erase_by_data_subject(
        self,
        data_subject_id: str,
        *,
        tenant_id: str | None = None,
    ) -> ErasureRecord:
        """Delete physical chunks and vectors, compact inverted index, and verify zero residue."""
        to_delete = sorted(
            chunk_id
            for chunk_id, chunk in self._chunks.items()
            if chunk.data_subject_id == data_subject_id
            and (tenant_id is None or chunk.tenant_id == tenant_id)
        )

        for chunk_id in to_delete:
            del self._chunks[chunk_id]
            self._vectors.pop(chunk_id, None)

        # Full index compaction eliminates residual ghost terms from deleted chunks.
        self._rebuild_inverted_index()

        # Post-erasure verification check (Art. 17 + Art. 30 auditability).
        remaining_chunks = [
            c
            for c in self._chunks.values()
            if c.data_subject_id == data_subject_id
            and (tenant_id is None or c.tenant_id == tenant_id)
        ]
        remaining_vectors = [cid for cid in to_delete if cid in self._vectors]
        verified_absent = len(remaining_chunks) == 0 and len(remaining_vectors) == 0

        record = ErasureRecord(
            data_subject_id=data_subject_id,
            tenant_id=tenant_id,
            deleted_chunk_ids=to_delete,
            index_compacted=True,
            verified_absent=verified_absent,
        )
        self.erasure_audit_log.append(record)
        return record

    async def list_documents(
        self,
        *,
        tenant_id: str | None = None,
        include_all_tenants: bool = False,
        data_subject_id: str | None = None,
    ) -> list[DocumentSummary]:
        grouped: dict[tuple[str, str | None], list[DocumentChunk]] = {}
        for chunk in self._chunks.values():
            if include_all_tenants:
                if tenant_id is not None and chunk.tenant_id != tenant_id:
                    continue
            elif not _is_tenant_visible(chunk, tenant_id):
                continue
            if data_subject_id is not None and chunk.data_subject_id != data_subject_id:
                continue
            grouped.setdefault((chunk.doc_id, chunk.tenant_id), []).append(chunk)

        summaries: list[DocumentSummary] = []
        for (doc_id, doc_tenant), chunks in sorted(
            grouped.items(), key=lambda pair: (pair[0][0], pair[0][1] or "")
        ):
            first = sorted(chunks, key=lambda c: c.chunk_index)[0]
            source_file = first.metadata.get("source_file")
            summaries.append(
                DocumentSummary(
                    doc_id=doc_id,
                    title=first.title,
                    tenant_id=doc_tenant,
                    data_subject_id=first.data_subject_id,
                    trust_level=first.trust_level,
                    chunk_count=len(chunks),
                    source_file=str(source_file) if isinstance(source_file, str) else None,
                )
            )
        return summaries

    async def delete_document(
        self,
        doc_id: str,
        *,
        tenant_id: str | None = None,
        include_all_tenants: bool = False,
    ) -> list[str]:
        to_delete: list[str] = []
        for chunk_id, chunk in self._chunks.items():
            if chunk.doc_id != doc_id:
                continue
            if include_all_tenants:
                if tenant_id is not None and chunk.tenant_id != tenant_id:
                    continue
            else:
                # Non-admin users can delete ONLY documents owned by their exact tenant.
                if tenant_id is None or chunk.tenant_id != tenant_id:
                    continue
            to_delete.append(chunk_id)

        to_delete.sort()
        if not to_delete:
            return []

        for chunk_id in to_delete:
            del self._chunks[chunk_id]
            self._vectors.pop(chunk_id, None)
        self._rebuild_inverted_index()
        return to_delete

    def _rebuild_inverted_index(self) -> None:
        rebuilt: dict[str, set[str]] = {}
        for chunk_id, chunk in self._chunks.items():
            for token in set(tokenize(_chunk_searchable_text(chunk))):
                rebuilt.setdefault(token, set()).add(chunk_id)
        self._inverted_index = rebuilt


PGVECTOR_DDL_TEMPLATE = """
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS document_chunks (
    chunk_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    tenant_id TEXT,
    data_subject_id TEXT,
    trust_level TEXT NOT NULL DEFAULT 'internal_unverified',
    metadata JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    embedding vector({dimensions}) NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_document_chunks_tenant ON document_chunks (tenant_id);
CREATE INDEX IF NOT EXISTS idx_document_chunks_subject ON document_chunks (data_subject_id);
CREATE INDEX IF NOT EXISTS idx_document_chunks_hnsw
    ON document_chunks USING hnsw (embedding vector_cosine_ops);
"""


def _vector_literal(values: Sequence[float]) -> str:
    return "[" + ",".join(f"{v:.8f}" for v in values) + "]"


class PgVectorStore:
    """Optional PostgreSQL + pgvector store enforcing tenant filtering and HNSW reindexing."""

    def __init__(
        self,
        *,
        database_url: str | None = None,
        dimensions: int = 256,
        rrf_k: int = DEFAULT_RRF_K,
        connection: Any | None = None,
    ) -> None:
        if rrf_k < 1:
            raise ValueError("rrf_k must be at least 1.")
        self._database_url = database_url
        self._dimensions = dimensions
        self._rrf_k = rrf_k
        self._injected_connection = connection

    def _connect(self) -> Any:
        if self._injected_connection is not None:
            return self._injected_connection
        if not self._database_url:
            raise ValueError("PgVectorStore requires database_url.")
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError(
                "The 'psycopg' package is not installed. Run: uv sync --extra pgvector"
            ) from exc
        return psycopg.connect(self._database_url)

    @contextmanager
    def _connection_scope(self) -> Iterator[Any]:
        if self._injected_connection is not None:
            yield self._injected_connection
            return
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    def ensure_schema(self) -> None:
        """Create table and HNSW/metadata indexes if missing."""
        ddl = PGVECTOR_DDL_TEMPLATE.format(dimensions=self._dimensions)
        with self._connection_scope() as conn:
            with conn.cursor() as cur:
                cur.execute(ddl)
            conn.commit()

    async def count_chunks(self) -> int:
        """Return total number of rows currently indexed in document_chunks."""
        with self._connection_scope() as conn, conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM document_chunks")
            row = cur.fetchone()
            return int(row[0]) if row is not None else 0

    async def clear(self) -> int:
        """Delete all chunks from document_chunks and rebuild the HNSW index."""
        with self._connection_scope() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM document_chunks RETURNING chunk_id")
                deleted_count = len(cur.fetchall())
                cur.execute("REINDEX INDEX idx_document_chunks_hnsw")
            conn.commit()
        return deleted_count

    async def upsert(
        self,
        chunks: Sequence[DocumentChunk],
        vectors: Sequence[Sequence[float]],
    ) -> int:
        if len(chunks) != len(vectors):
            raise ValueError("chunks and vectors must have the same length.")
        if not chunks:
            return 0

        sql = """
        INSERT INTO document_chunks (
            chunk_id, doc_id, title, content, chunk_index,
            tenant_id, data_subject_id, trust_level, metadata, embedding
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::vector)
        ON CONFLICT (chunk_id) DO UPDATE SET
            title = EXCLUDED.title,
            content = EXCLUDED.content,
            tenant_id = EXCLUDED.tenant_id,
            data_subject_id = EXCLUDED.data_subject_id,
            trust_level = EXCLUDED.trust_level,
            metadata = EXCLUDED.metadata,
            embedding = EXCLUDED.embedding
        """
        with self._connection_scope() as conn:
            with conn.cursor() as cur:
                for chunk, vec in zip(chunks, vectors, strict=True):
                    cur.execute(
                        sql,
                        (
                            chunk.chunk_id,
                            chunk.doc_id,
                            chunk.title,
                            chunk.content,
                            chunk.chunk_index,
                            chunk.tenant_id,
                            chunk.data_subject_id,
                            chunk.trust_level,
                            json.dumps(chunk.metadata),
                            _vector_literal(vec),
                        ),
                    )
            conn.commit()
        return len(chunks)

    async def search(
        self,
        query_text: str,
        query_vector: Sequence[float],
        *,
        top_k: int = 5,
        tenant_id: str | None = None,
    ) -> list[ScoredChunk]:
        vec_lit = _vector_literal(query_vector)
        candidate_limit = max(top_k * 4, 20)
        if tenant_id is None:
            sql = """
            SELECT chunk_id, doc_id, title, content, chunk_index,
                   tenant_id, data_subject_id, trust_level, metadata,
                   1 - (embedding <=> %s::vector) AS similarity
            FROM document_chunks
            WHERE tenant_id IS NULL
            ORDER BY embedding <=> %s::vector
            LIMIT %s
            """
            params: tuple[Any, ...] = (vec_lit, vec_lit, candidate_limit)
        else:
            sql = """
            SELECT chunk_id, doc_id, title, content, chunk_index,
                   tenant_id, data_subject_id, trust_level, metadata,
                   1 - (embedding <=> %s::vector) AS similarity
            FROM document_chunks
            WHERE tenant_id IS NULL OR tenant_id = %s
            ORDER BY embedding <=> %s::vector
            LIMIT %s
            """
            params = (vec_lit, tenant_id, vec_lit, candidate_limit)

        with self._connection_scope() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()

        chunks: list[DocumentChunk] = []
        vector_scores: dict[str, float] = {}
        for row in rows:
            raw_meta = row[8] if isinstance(row[8], dict) else {}
            raw_section = raw_meta.get("section")
            raw_page = raw_meta.get("page")
            parsed_page = raw_page if isinstance(raw_page, int) and raw_page >= 1 else None
            chunk = DocumentChunk(
                chunk_id=str(row[0]),
                doc_id=str(row[1]),
                title=str(row[2]),
                content=str(row[3]),
                chunk_index=int(row[4]),
                section=str(raw_section) if isinstance(raw_section, str) and raw_section else None,
                page=parsed_page,
                tenant_id=row[5],
                data_subject_id=row[6],
                trust_level=cast(SourceTrustLevel, str(row[7])),
                metadata=raw_meta,
            )
            chunks.append(chunk)
            vector_scores[chunk.chunk_id] = max(0.0, float(row[9]))

        if not chunks:
            return []

        query_tokens = list(dict.fromkeys(tokenize(query_text)))
        token_sets = {c.chunk_id: set(tokenize(_chunk_searchable_text(c))) for c in chunks}
        total_docs = max(1, len(chunks))
        idf: dict[str, float] = {}
        for tok in query_tokens:
            matching = sum(1 for tok_set in token_sets.values() if tok in tok_set)
            idf[tok] = math.log((total_docs + 1) / (matching + 1)) + 1.0
        max_idf_sum = sum(idf.values()) or 1.0

        lexical_scores = {
            c.chunk_id: (
                sum(idf[tok] for tok in query_tokens if tok in token_sets[c.chunk_id]) / max_idf_sum
                if query_tokens
                else 0.0
            )
            for c in chunks
        }
        fused = reciprocal_rank_fusion(
            chunks,
            vector_scores=vector_scores,
            lexical_scores=lexical_scores,
            rrf_k=self._rrf_k,
        )
        return fused[:top_k]

    async def erase_by_data_subject(
        self,
        data_subject_id: str,
        *,
        tenant_id: str | None = None,
    ) -> ErasureRecord:
        """Delete matching rows, REINDEX HNSW to purge ghost vectors, and verify 0 remaining."""
        with self._connection_scope() as conn:
            with conn.cursor() as cur:
                if tenant_id is None:
                    cur.execute(
                        "DELETE FROM document_chunks WHERE data_subject_id = %s RETURNING chunk_id",
                        (data_subject_id,),
                    )
                else:
                    cur.execute(
                        "DELETE FROM document_chunks "
                        "WHERE data_subject_id = %s AND tenant_id = %s RETURNING chunk_id",
                        (data_subject_id, tenant_id),
                    )
                deleted_ids = [str(row[0]) for row in cur.fetchall()]

                # Reindex HNSW structure to avoid ghost-vector reconstruction from graphs.
                cur.execute("REINDEX INDEX idx_document_chunks_hnsw")

                if tenant_id is None:
                    cur.execute(
                        "SELECT COUNT(*) FROM document_chunks WHERE data_subject_id = %s",
                        (data_subject_id,),
                    )
                else:
                    cur.execute(
                        "SELECT COUNT(*) FROM document_chunks "
                        "WHERE data_subject_id = %s AND tenant_id = %s",
                        (data_subject_id, tenant_id),
                    )
                remaining = int(cur.fetchone()[0])

            conn.commit()
        return ErasureRecord(
            data_subject_id=data_subject_id,
            tenant_id=tenant_id,
            deleted_chunk_ids=sorted(deleted_ids),
            index_compacted=True,
            verified_absent=remaining == 0,
        )

    async def list_documents(
        self,
        *,
        tenant_id: str | None = None,
        include_all_tenants: bool = False,
        data_subject_id: str | None = None,
    ) -> list[DocumentSummary]:
        clauses: list[str] = []
        params: list[Any] = []
        if include_all_tenants:
            if tenant_id is not None:
                clauses.append("tenant_id = %s")
                params.append(tenant_id)
        elif tenant_id is None:
            clauses.append("tenant_id IS NULL")
        else:
            clauses.append("(tenant_id IS NULL OR tenant_id = %s)")
            params.append(tenant_id)

        if data_subject_id is not None:
            clauses.append("data_subject_id = %s")
            params.append(data_subject_id)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
        SELECT doc_id,
               tenant_id,
               MIN(title) AS title,
               MAX(data_subject_id) AS data_subject_id,
               MIN(trust_level) AS trust_level,
               COUNT(*) AS chunk_count,
               MAX(metadata->>'source_file') AS source_file
        FROM document_chunks
        {where_sql}
        GROUP BY doc_id, tenant_id
        ORDER BY doc_id, tenant_id NULLS FIRST
        """
        with self._connection_scope() as conn, conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            rows = cur.fetchall()

        return [
            DocumentSummary(
                doc_id=str(row[0]),
                tenant_id=row[1],
                title=str(row[2]),
                data_subject_id=row[3],
                trust_level=cast(SourceTrustLevel, str(row[4])),
                chunk_count=int(row[5]),
                source_file=str(row[6]) if row[6] is not None else None,
            )
            for row in rows
        ]

    async def delete_document(
        self,
        doc_id: str,
        *,
        tenant_id: str | None = None,
        include_all_tenants: bool = False,
    ) -> list[str]:
        clauses = ["doc_id = %s"]
        params: list[Any] = [doc_id]
        if include_all_tenants:
            if tenant_id is not None:
                clauses.append("tenant_id = %s")
                params.append(tenant_id)
        else:
            if tenant_id is None:
                return []
            clauses.append("tenant_id = %s")
            params.append(tenant_id)

        with self._connection_scope() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"DELETE FROM document_chunks WHERE {' AND '.join(clauses)} RETURNING chunk_id",
                    tuple(params),
                )
                deleted_ids = sorted(str(row[0]) for row in cur.fetchall())
                if deleted_ids:
                    cur.execute("REINDEX INDEX idx_document_chunks_hnsw")
            conn.commit()
        return deleted_ids
