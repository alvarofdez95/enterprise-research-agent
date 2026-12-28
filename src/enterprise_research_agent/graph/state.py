"""LangGraph state definitions for multi-source parallel research execution."""

import operator
from typing import Annotated, TypedDict

from enterprise_research_agent.observability.audit import AuditEvent
from enterprise_research_agent.schemas.llm import LLMUsage
from enterprise_research_agent.schemas.research import (
    ConversationTurn,
    Evidence,
    ResearchDepth,
    ResearchPlan,
    ResearchReport,
    ToolName,
)
from enterprise_research_agent.services.citations import CitationValidationResult


class ToolTaskState(TypedDict):
    """Input payload dispatched to each parallel tool worker via LangGraph Send."""

    run_id: str
    trace_id: str
    tool_name: ToolName
    sub_query: str
    tenant_id: str | None


class ResearchState(TypedDict):
    """Shared state flowing through router, parallel workers, fusion, synthesis, and validation."""

    run_id: str
    trace_id: str
    query: str
    depth: ResearchDepth
    research_round: int
    tenant_id: str | None
    conversation_id: str | None
    conversation_history: list[ConversationTurn]
    plan: ResearchPlan | None
    active_plan: ResearchPlan | None
    raw_evidence: Annotated[list[Evidence], operator.add]
    fused_evidence: list[Evidence]
    report: ResearchReport | None
    citation_validation: CitationValidationResult | None
    usage: Annotated[list[LLMUsage], operator.add]
    errors: Annotated[list[str], operator.add]
    steps_executed: Annotated[int, operator.add]
    tool_calls_executed: Annotated[int, operator.add]
    fallback_attempted: bool
    repair_attempts: int
    audit_trail: Annotated[list[AuditEvent], operator.add]
