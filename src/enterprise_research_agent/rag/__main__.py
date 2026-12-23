"""Standalone CLI for ingesting documents into the configured RAG vector store."""

import argparse
import asyncio
import time
import uuid
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from enterprise_research_agent.config import RetrieverBackend, Settings, get_settings
from enterprise_research_agent.observability.audit import configure_json_logging, emit_audit_event
from enterprise_research_agent.rag.ingestion import load_documents_from_dir
from enterprise_research_agent.rag.retriever import RAGRetriever
from enterprise_research_agent.tools.registry import create_rag_retriever, default_documents_dir


class IngestSummary(BaseModel):
    """Structured summary emitted after running standalone RAG ingestion."""

    backend: RetrieverBackend
    documents_dir: str
    reset: bool = False
    cleared_chunks: int = Field(default=0, ge=0)
    documents_loaded: int = Field(default=0, ge=0)
    chunks_indexed: int = Field(default=0, ge=0)
    total_chunks: int = Field(default=0, ge=0)
    duration_ms: float = Field(default=0.0, ge=0.0)


async def run_ingestion(
    documents_dir: Path,
    *,
    reset: bool = False,
    settings: Settings | None = None,
    retriever: RAGRetriever | None = None,
) -> IngestSummary:
    """Ensure store schema, optionally reset existing chunks, and ingest a document directory."""
    if not documents_dir.is_dir():
        raise FileNotFoundError(f"Documents directory not found: {documents_dir}")

    active_settings = settings or get_settings()
    active_retriever = retriever or create_rag_retriever(active_settings)

    started = time.perf_counter()
    active_retriever.ensure_store_schema()

    cleared_chunks = 0
    if reset:
        cleared_chunks = await active_retriever.reset()

    documents = load_documents_from_dir(documents_dir)
    chunks_indexed = await active_retriever.ingest_documents(documents)
    total_chunks = await active_retriever.count_chunks()
    duration_ms = round((time.perf_counter() - started) * 1000.0, 2)

    emit_audit_event(
        run_id=f"ingest-{uuid.uuid4().hex[:8]}",
        event_type="rag_ingested",
        node="rag_ingest",
        duration_ms=duration_ms,
        status="ok" if chunks_indexed > 0 else "warning",
        details={
            "backend": active_settings.retriever_backend,
            "documents_loaded": len(documents),
            "chunks_indexed": chunks_indexed,
            "cleared_chunks": cleared_chunks,
            "total_chunks": total_chunks,
            "reset": reset,
        },
    )

    return IngestSummary(
        backend=active_settings.retriever_backend,
        documents_dir=str(documents_dir),
        reset=reset,
        cleared_chunks=cleared_chunks,
        documents_loaded=len(documents),
        chunks_indexed=chunks_indexed,
        total_chunks=total_chunks,
        duration_ms=duration_ms,
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for enterprise-research-ingest."""
    parser = argparse.ArgumentParser(
        prog="enterprise-research-ingest",
        description="Index Markdown/text documents into the configured RAG backend.",
    )
    parser.add_argument(
        "--documents-dir",
        type=Path,
        default=None,
        help="Directory containing documents to index (defaults to data/documents).",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Clear existing chunks in the configured vector store before ingesting.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="output_json",
        help="Print the IngestSummary payload as JSON.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Execute the standalone RAG ingestion CLI and return a process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        settings = get_settings()
    except ValidationError as exc:
        print(f"Configuration error:\n{exc}")
        return 1

    configure_json_logging(settings.log_level)
    resolved_dir = args.documents_dir or default_documents_dir() or Path("data/documents")

    try:
        summary = asyncio.run(
            run_ingestion(
                resolved_dir,
                reset=args.reset,
                settings=settings,
            )
        )
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        print(f"Ingestion failed: {exc}")
        return 1

    if args.output_json:
        print(summary.model_dump_json(indent=2))
    else:
        print(
            f"Indexed {summary.chunks_indexed} chunks from {summary.documents_loaded} documents "
            f"into '{summary.backend}' store (total chunks: {summary.total_chunks}, "
            f"cleared: {summary.cleared_chunks}, duration: {summary.duration_ms} ms)."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
