"""Document loading with frontmatter metadata parsing, PDF text extraction, and chunking."""

import contextlib
import re
import zlib
from pathlib import Path
from typing import cast

from enterprise_research_agent.rag.models import Document, DocumentChunk
from enterprise_research_agent.schemas.research import SourceTrustLevel

ALLOWED_DOCUMENT_EXTENSIONS: frozenset[str] = frozenset({".md", ".txt", ".pdf"})

_ALLOWED_CONTENT_TYPES: dict[str, frozenset[str]] = {
    ".md": frozenset(
        {"", "text/markdown", "text/x-markdown", "text/plain", "application/octet-stream"}
    ),
    ".txt": frozenset({"", "text/plain", "application/octet-stream"}),
    ".pdf": frozenset({"", "application/pdf", "application/octet-stream"}),
}

_VALID_TRUST_LEVELS: set[str] = {
    "verified_internal",
    "internal_unverified",
    "external_untrusted",
}

_PDF_STREAM_RE = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", flags=re.DOTALL)
_PDF_TEXT_BLOCK_RE = re.compile(rb"BT\b(.*?)\bET", flags=re.DOTALL)
_SAFE_DOC_ID_RE = re.compile(r"[^A-Za-z0-9._-]+")


class DocumentTooLargeError(ValueError):
    """Raised when an uploaded document exceeds the configured maximum byte size."""


class UnsupportedDocumentTypeError(ValueError):
    """Raised when an uploaded file has a disallowed extension or mismatched MIME/magic bytes."""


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


def _unescape_pdf_literal(raw: bytes) -> str:
    out = bytearray()
    idx = 0
    length = len(raw)
    while idx < length:
        ch = raw[idx]
        if ch == 0x5C and idx + 1 < length:  # backslash escape
            nxt = raw[idx + 1]
            escape_map = {
                ord("n"): b"\n",
                ord("r"): b"\r",
                ord("t"): b"\t",
                ord("b"): b"\b",
                ord("f"): b"\f",
                ord("("): b"(",
                ord(")"): b")",
                ord("\\"): b"\\",
            }
            if nxt in escape_map:
                out.extend(escape_map[nxt])
                idx += 2
                continue
            if 0x30 <= nxt <= 0x37:  # octal escape \ddd
                oct_digits = raw[idx + 1 : idx + 4]
                digits = bytearray()
                for byte in oct_digits:
                    if 0x30 <= byte <= 0x37:
                        digits.append(byte)
                    else:
                        break
                if digits:
                    out.append(int(digits.decode("ascii"), 8) & 0xFF)
                    idx += 1 + len(digits)
                    continue
        out.append(ch)
        idx += 1
    return out.decode("latin-1", errors="replace")


def _extract_pdf_strings(block: bytes) -> list[str]:
    """Extract literal parenthesized strings from a PDF text object (BT ... ET)."""
    pieces: list[str] = []
    idx = 0
    length = len(block)
    while idx < length:
        if block[idx] == ord("("):
            depth = 1
            start = idx + 1
            idx += 1
            while idx < length and depth > 0:
                if block[idx] == 0x5C:  # escaped character
                    idx += 2
                    continue
                if block[idx] == ord("("):
                    depth += 1
                elif block[idx] == ord(")"):
                    depth -= 1
                idx += 1
            raw_literal = block[start : idx - 1] if depth == 0 else block[start:]
            text = _unescape_pdf_literal(raw_literal).strip()
            if text:
                pieces.append(text)
        else:
            idx += 1
    return pieces


def extract_pdf_text(raw_bytes: bytes) -> str:
    """Extract readable text from uncompressed or FlateDecode PDF 1.x content streams."""
    if not raw_bytes.lstrip().startswith(b"%PDF-"):
        raise UnsupportedDocumentTypeError("Uploaded .pdf file is missing a valid %PDF- header.")

    lines: list[str] = []
    for match in _PDF_STREAM_RE.finditer(raw_bytes):
        stream_data = match.group(1)
        candidates = [stream_data]
        with contextlib.suppress(zlib.error):
            candidates.insert(0, zlib.decompress(stream_data))

        for candidate in candidates:
            if b"BT" not in candidate or b"ET" not in candidate:
                continue
            found_any = False
            for text_block in _PDF_TEXT_BLOCK_RE.finditer(candidate):
                extracted = _extract_pdf_strings(text_block.group(1))
                if extracted:
                    lines.extend(extracted)
                    found_any = True
            if found_any:
                break

    if not lines:
        for text_block in _PDF_TEXT_BLOCK_RE.finditer(raw_bytes):
            lines.extend(_extract_pdf_strings(text_block.group(1)))

    joined = "\n".join(line for line in lines if line.strip()).strip()
    if not joined:
        raise ValueError("Could not extract readable text from uploaded PDF.")
    return joined


def sanitize_doc_id(raw_id: str) -> str:
    """Normalize a filename stem or custom doc_id into a safe URL-friendly identifier."""
    cleaned = _SAFE_DOC_ID_RE.sub("_", raw_id.strip()).strip("._-")
    if not cleaned:
        raise ValueError("Document identifier cannot be empty after sanitization.")
    return cleaned[:128]


def parse_uploaded_document(
    *,
    filename: str,
    raw_bytes: bytes,
    tenant_id: str | None,
    data_subject_id: str | None = None,
    title: str | None = None,
    doc_id: str | None = None,
    trust_level: SourceTrustLevel = "internal_unverified",
    content_type: str | None = None,
    max_bytes: int = 5_242_880,
) -> Document:
    """Validate file type/size and parse an uploaded .md, .txt, or .pdf into a Document."""
    safe_filename = Path(filename or "").name.strip()
    if not safe_filename:
        raise UnsupportedDocumentTypeError("Uploaded file must include a valid filename.")

    ext = Path(safe_filename).suffix.lower()
    if ext not in ALLOWED_DOCUMENT_EXTENSIONS:
        allowed_csv = ", ".join(sorted(ALLOWED_DOCUMENT_EXTENSIONS))
        raise UnsupportedDocumentTypeError(
            f"Unsupported file extension {ext!r}; allowed extensions: {allowed_csv}."
        )

    normalized_mime = (content_type or "").split(";", 1)[0].strip().lower()
    if normalized_mime not in _ALLOWED_CONTENT_TYPES[ext]:
        raise UnsupportedDocumentTypeError(
            f"Unsupported content type {normalized_mime!r} for {ext} upload."
        )

    if not raw_bytes:
        raise ValueError("Uploaded file is empty.")
    if len(raw_bytes) > max_bytes:
        raise DocumentTooLargeError(
            f"Uploaded file exceeds maximum allowed size of {max_bytes} bytes."
        )

    if trust_level not in _VALID_TRUST_LEVELS:
        raise ValueError(f"Unsupported trust_level {trust_level!r}.")

    headers: dict[str, str] = {}
    if ext == ".pdf":
        body = extract_pdf_text(raw_bytes)
    else:
        try:
            decoded = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("Text/Markdown uploads must be valid UTF-8.") from exc
        headers, body = _parse_frontmatter(decoded)
        # Never allow uploaded frontmatter to spoof tenant_id or escalate trust_level.
        headers.pop("tenant_id", None)
        headers.pop("trust_level", None)

    stem = Path(safe_filename).stem
    resolved_doc_id = sanitize_doc_id(doc_id or headers.pop("doc_id", stem))
    resolved_title = (
        title.strip()
        if title and title.strip()
        else headers.pop("title", stem.replace("_", " ").replace("-", " ").title())
    )
    resolved_subject = (
        data_subject_id.strip()
        if data_subject_id and data_subject_id.strip()
        else headers.pop("data_subject_id", None)
    )
    if resolved_subject is not None and not resolved_subject.strip():
        resolved_subject = None

    metadata: dict[str, str | int | float | bool | None] = {
        "source_file": safe_filename,
        "file_type": ext.lstrip("."),
        "uploaded": True,
        **headers,
    }
    return Document(
        doc_id=resolved_doc_id,
        title=resolved_title,
        content=body,
        tenant_id=tenant_id,
        data_subject_id=resolved_subject,
        trust_level=trust_level,
        metadata=metadata,
    )


def load_documents_from_dir(directory: Path) -> list[Document]:
    """Load all .md, .txt, and .pdf files from a directory in deterministic sorted order."""
    if not directory.exists():
        return []

    paths = sorted(
        p
        for p in directory.iterdir()
        if p.is_file() and p.suffix.lower() in ALLOWED_DOCUMENT_EXTENSIONS
    )
    loaded: list[Document] = []
    for path in paths:
        if path.suffix.lower() == ".pdf":
            loaded.append(
                parse_uploaded_document(
                    filename=path.name,
                    raw_bytes=path.read_bytes(),
                    tenant_id=None,
                )
            )
        else:
            loaded.append(parse_markdown_document(path))
    return loaded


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
