"""Document loading with frontmatter metadata parsing and metadata-preserving chunking."""

from pathlib import Path
from typing import cast

from enterprise_research_agent.rag.models import Document, DocumentChunk
from enterprise_research_agent.schemas.research import SourceTrustLevel

_VALID_TRUST_LEVELS: set[str] = {
    "verified_internal",
    "internal_unverified",
    "external_untrusted",
}


def _parse_frontmatter(raw_text: str) -> tuple[dict[str, str], str]:
    """Parse simple YAML-style key: value frontmatter without requiring external YAML deps."""
    lines = raw_text.splitlines()
    if len(lines) < 3 or lines[0].strip() != "---":
        return {}, raw_text.strip()

    end_index: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_index = idx
            break

    if end_index is None:
        return {}, raw_text.strip()

    headers: dict[str, str] = {}
    for line in lines[1:end_index]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or ":" not in stripped:
            continue
        key, value = stripped.split(":", 1)
        clean_val = value.strip().strip('"').strip("'")
        if clean_val.lower() not in {"", "null", "none"}:
            headers[key.strip()] = clean_val

    body = "\n".join(lines[end_index + 1 :]).strip()
    return headers, body


def parse_markdown_document(path: Path) -> Document:
    """Read a Markdown or plain-text file and extract provenance/privacy metadata."""
    raw = path.read_text(encoding="utf-8")
    headers, body = _parse_frontmatter(raw)

    doc_id = headers.pop("doc_id", path.stem)
    title = headers.pop("title", path.stem.replace("_", " ").title())
    tenant_id = headers.pop("tenant_id", None)
    data_subject_id = headers.pop("data_subject_id", None)

    raw_trust = headers.pop("trust_level", "internal_unverified")
    if raw_trust not in _VALID_TRUST_LEVELS:
        raise ValueError(f"Unsupported trust_level {raw_trust!r} in {path.name}.")
    trust_level = cast(SourceTrustLevel, raw_trust)

    metadata: dict[str, str | int | float | bool | None] = {
        "source_file": path.name,
        **headers,
    }
    return Document(
        doc_id=doc_id,
        title=title,
        content=body,
        tenant_id=tenant_id,
        data_subject_id=data_subject_id,
        trust_level=trust_level,
        metadata=metadata,
    )


def load_documents_from_dir(directory: Path) -> list[Document]:
    """Load all .md and .txt files from a directory in deterministic sorted order."""
    if not directory.exists():
        return []

    paths = sorted(
        p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in {".md", ".txt"}
    )
    return [parse_markdown_document(path) for path in paths]


def chunk_document(
    doc: Document,
    *,
    chunk_size: int = 600,
    chunk_overlap: int = 100,
) -> list[DocumentChunk]:
    """Split a document into overlapping paragraph-aware chunks preserving all security metadata."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive.")
    if chunk_overlap < 0 or chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap must satisfy 0 <= chunk_overlap < chunk_size.")

    paragraphs = [p.strip() for p in doc.content.split("\n\n") if p.strip()]
    raw_chunks: list[str] = []
    current = ""

    for paragraph in paragraphs:
        if len(paragraph) > chunk_size:
            if current:
                raw_chunks.append(current)
                current = ""
            step = chunk_size - chunk_overlap
            for start in range(0, len(paragraph), step):
                piece = paragraph[start : start + chunk_size].strip()
                if piece:
                    raw_chunks.append(piece)
                if start + chunk_size >= len(paragraph):
                    break
            continue

        candidate = f"{current}\n\n{paragraph}" if current else paragraph
        if len(candidate) <= chunk_size:
            current = candidate
        else:
            if current:
                raw_chunks.append(current)
                overlap_tail = current[-chunk_overlap:].strip() if chunk_overlap > 0 else ""
                candidate_with_overlap = (
                    f"{overlap_tail}\n\n{paragraph}" if overlap_tail else paragraph
                )
                current = (
                    candidate_with_overlap
                    if len(candidate_with_overlap) <= chunk_size
                    else paragraph
                )
            else:
                current = paragraph

    if current:
        raw_chunks.append(current)

    return [
        DocumentChunk(
            chunk_id=f"{doc.doc_id}#chunk-{idx}",
            doc_id=doc.doc_id,
            title=doc.title,
            content=text,
            chunk_index=idx,
            tenant_id=doc.tenant_id,
            data_subject_id=doc.data_subject_id,
            trust_level=doc.trust_level,
            metadata=dict(doc.metadata),
        )
        for idx, text in enumerate(raw_chunks)
    ]
