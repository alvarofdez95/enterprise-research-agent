"""Deterministic verification of report citations and Art. 50 disclosure compliance."""

import re
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field

from enterprise_research_agent.schemas.research import (
    DEFAULT_AI_TRANSPARENCY_NOTICE,
    Evidence,
    ResearchReport,
)

CitationIssueCode = Literal[
    "unknown_evidence_id",
    "missing_url",
    "unreferenced_inline_id",
    "uncited_report",
    "duplicate_claim",
    "tampered_notice",
]

_BRACKET_GROUP_RE = re.compile(r"\[([^\[\]]+)\]")
_INLINE_CITATION_GROUP_RE = re.compile(r"^\s*E\d+(?:\s*[,;]\s*E\d+)*\s*$")
_EVIDENCE_TOKEN_RE = re.compile(r"E\d+")


def _extract_inline_citations(text: str) -> list[str]:
    """Extract ordered unique inline evidence markers such as [E1], [E0], or [E1, E2]."""
    extracted: list[str] = []
    for match in _BRACKET_GROUP_RE.finditer(text):
        inner = match.group(1)
        if not _INLINE_CITATION_GROUP_RE.match(inner):
            continue
        for token in _EVIDENCE_TOKEN_RE.findall(inner):
            if token not in extracted:
                extracted.append(token)
    return extracted


class CitationIssue(BaseModel):
    """Single deterministic citation or compliance verification failure."""

    code: CitationIssueCode
    evidence_id: str | None = None
    message: str


class CitationValidationResult(BaseModel):
    """Outcome of validating a ResearchReport against fused evidence."""

    is_valid: bool
    issues: list[CitationIssue] = Field(default_factory=list)
    valid_cited_ids: list[str] = Field(default_factory=list)


def validate_citations(
    report: ResearchReport,
    evidence: Sequence[Evidence],
) -> CitationValidationResult:
    """Verify citations map to fused evidence and the Art. 50 disclosure is intact."""
    evidence_map: dict[str, Evidence] = {item.evidence_id: item for item in evidence}
    issues: list[CitationIssue] = []
    valid_cited_ids: list[str] = []

    if report.generated_by_ai_notice != DEFAULT_AI_TRANSPARENCY_NOTICE:
        issues.append(
            CitationIssue(
                code="tampered_notice",
                evidence_id=None,
                message=(
                    "Report generated_by_ai_notice does not match the canonical "
                    "EU AI Act Art. 50 disclosure."
                ),
            )
        )

    for evidence_id in report.cited_evidence_ids:
        item = evidence_map.get(evidence_id)
        if item is None:
            issues.append(
                CitationIssue(
                    code="unknown_evidence_id",
                    evidence_id=evidence_id,
                    message=(
                        f"Cited evidence ID '{evidence_id}' does not exist in retrieved evidence."
                    ),
                )
            )
            continue

        valid_cited_ids.append(evidence_id)
        if item.source_type == "web_search" and (
            not item.url or not item.url.startswith(("http://", "https://"))
        ):
            issues.append(
                CitationIssue(
                    code="missing_url",
                    evidence_id=evidence_id,
                    message=f"Web evidence '{evidence_id}' is missing a valid http(s) URL.",
                )
            )

    inline_sections: dict[str, list[str]] = {}
    for section_name, section_text in (
        ("executive_summary", report.executive_summary),
        ("analysis", report.analysis),
    ):
        for inline_id in _extract_inline_citations(section_text):
            inline_sections.setdefault(inline_id, []).append(section_name)

    cited_set = set(report.cited_evidence_ids)
    for inline_id, sections in inline_sections.items():
        where = ", ".join(sections)
        if inline_id not in evidence_map:
            if inline_id not in cited_set:
                issues.append(
                    CitationIssue(
                        code="unknown_evidence_id",
                        evidence_id=inline_id,
                        message=(
                            f"Inline citation '[{inline_id}]' in {where} does not exist "
                            "in retrieved evidence."
                        ),
                    )
                )
        elif inline_id not in cited_set:
            issues.append(
                CitationIssue(
                    code="unreferenced_inline_id",
                    evidence_id=inline_id,
                    message=(
                        f"Inline citation '[{inline_id}]' in {where} was used in text but "
                        "omitted from cited_evidence_ids."
                    ),
                )
            )

    seen_claims: set[tuple[str, str]] = set()
    for finding in report.key_findings:
        key = (finding.evidence_id, finding.claim.strip().lower())
        if key in seen_claims:
            issues.append(
                CitationIssue(
                    code="duplicate_claim",
                    evidence_id=finding.evidence_id,
                    message=f"Duplicate finding claim for '{finding.evidence_id}'.",
                )
            )
        seen_claims.add(key)

    if evidence and not valid_cited_ids:
        issues.append(
            CitationIssue(
                code="uncited_report",
                evidence_id=None,
                message="Retrieved evidence is available, but the report cited zero valid sources.",
            )
        )

    return CitationValidationResult(
        is_valid=len(issues) == 0,
        issues=issues,
        valid_cited_ids=valid_cited_ids,
    )
