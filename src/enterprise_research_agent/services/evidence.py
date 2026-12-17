"""Evidence deduplication, trust-tier ordering, and prompt-safe context formatting."""

from collections.abc import Sequence

from enterprise_research_agent.schemas.research import Evidence, SourceTrustLevel

_TRUST_RANK: dict[SourceTrustLevel, int] = {
    "verified_internal": 0,
    "internal_unverified": 1,
    "external_untrusted": 2,
}


def fuse_evidence(items: Sequence[Evidence]) -> list[Evidence]:
    """Deduplicate multi-source evidence by origin and assign canonical E1..En identifiers."""
    deduped: dict[tuple[str, str], tuple[int, Evidence]] = {}
    for arrival_idx, item in enumerate(items):
        key = (item.source_type, item.origin_id.strip().lower())
        existing = deduped.get(key)
        if existing is None or _TRUST_RANK[item.trust_level] < _TRUST_RANK[existing[1].trust_level]:
            first_idx = arrival_idx if existing is None else existing[0]
            deduped[key] = (first_idx, item)

    ordered = sorted(
        deduped.values(),
        key=lambda pair: (_TRUST_RANK[pair[1].trust_level], pair[0]),
    )

    return [
        evidence.model_copy(update={"evidence_id": f"E{idx}"})
        for idx, (_, evidence) in enumerate(ordered, start=1)
    ]


def build_evidence_context(evidence: Sequence[Evidence]) -> str:
    """Format evidence inside delimited blocks with explicit trust levels and escaped end tags."""
    if not evidence:
        return '<evidence_set empty="true" />'

    blocks: list[str] = ["<evidence_set>"]
    for item in evidence:
        safe_title = item.title.replace("</evidence>", "&lt;/evidence&gt;")
        safe_content = item.content.replace("</evidence>", "&lt;/evidence&gt;")
        url_line = f"URL: {item.url}\n" if item.url else ""
        blocks.append(
            f'<evidence id="{item.evidence_id}" source="{item.source_type}" '
            f'trust="{item.trust_level}" origin="{item.origin_id}">\n'
            f"Title: {safe_title}\n"
            f"{url_line}"
            f"Content:\n{safe_content}\n"
            f"</evidence>"
        )
    blocks.append("</evidence_set>")
    return "\n".join(blocks)
