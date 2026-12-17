"""Deterministic verification of report citations against retrieved evidence."""

import re
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field

from enterprise_research_agent.schemas.research import Evidence, ResearchReport

CitationIssueCode = Literal[
    "unknown_evidence_id",
    "missing_url",
    "unreferenced_inline_id",
    "uncited_report",
    "duplicate_claim",
]

_INLINE_CITATION_RE = re.compile(r"\[(E[1-9]\d*)\]")


class CitationIssue(BaseModel):
    """Single deterministic citation verification failure."""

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
    """Verify that every citation in the report maps to real retrieved evidence."""
    evidence_map: dict[str, Evidence] = {item.evidence_id: item for item in evidence}
    issues: list[CitationIssue] = []
    valid_cited_ids: list[str] = []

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

    inline_ids = list(
        dict.fromkeys(_INLINE_CITATION_RE.findall(f"{report.executive_summary}\n{report.analysis}"))
    )
    cited_set = set(report.cited_evidence_ids)
    for inline_id in inline_ids:
        if inline_id not in evidence_map:
            if inline_id not in cited_set:
                issues.append(
                    CitationIssue(
                        code="unknown_evidence_id",
                        evidence_id=inline_id,
                        message=(
                            f"Inline citation '[{inline_id}]' does not exist in retrieved evidence."
                        ),
                    )
                )
        elif inline_id not in cited_set:
            issues.append(
                CitationIssue(
                    code="unreferenced_inline_id",
                    evidence_id=inline_id,
                    message=(
                        f"Inline citation '[{inline_id}]' was used in text but omitted from "
                        "cited_evidence_ids."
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
