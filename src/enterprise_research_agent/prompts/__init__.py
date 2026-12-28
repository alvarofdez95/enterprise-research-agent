"""Prompt templates and message builders for routing and grounded synthesis."""

from enterprise_research_agent.prompts.research import (
    FOLLOWUP_ROUTER_SYSTEM_PROMPT,
    NL_TO_SQL_SYSTEM_PROMPT,
    REPAIR_SYSTEM_PROMPT,
    ROUTER_DEEP_ADDENDUM,
    ROUTER_SYSTEM_PROMPT,
    SYNTHESIS_SYSTEM_PROMPT,
    build_followup_router_messages,
    build_nl_to_sql_messages,
    build_repair_messages,
    build_router_messages,
    build_synthesis_messages,
)

__all__ = [
    "FOLLOWUP_ROUTER_SYSTEM_PROMPT",
    "NL_TO_SQL_SYSTEM_PROMPT",
    "REPAIR_SYSTEM_PROMPT",
    "ROUTER_DEEP_ADDENDUM",
    "ROUTER_SYSTEM_PROMPT",
    "SYNTHESIS_SYSTEM_PROMPT",
    "build_followup_router_messages",
    "build_nl_to_sql_messages",
    "build_repair_messages",
    "build_router_messages",
    "build_synthesis_messages",
]
