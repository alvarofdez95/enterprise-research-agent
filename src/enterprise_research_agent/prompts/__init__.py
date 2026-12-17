"""Prompt templates and message builders for routing and grounded synthesis."""

from enterprise_research_agent.prompts.research import (
    ROUTER_SYSTEM_PROMPT,
    SYNTHESIS_SYSTEM_PROMPT,
    build_router_messages,
    build_synthesis_messages,
)

__all__ = [
    "ROUTER_SYSTEM_PROMPT",
    "SYNTHESIS_SYSTEM_PROMPT",
    "build_router_messages",
    "build_synthesis_messages",
]
