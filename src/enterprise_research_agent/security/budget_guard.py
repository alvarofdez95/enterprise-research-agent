"""Operational budget guardrail preventing step loops, tool floods, and token Denial-of-Wallet."""

from collections.abc import Sequence

from enterprise_research_agent.schemas.llm import LLMUsage

# Minimum sequential orchestrator stages for one full research pass:
# router -> fuse_evidence -> synthesize -> validate_citations.
MIN_SEQUENTIAL_STEPS = 4


class BudgetExceededError(RuntimeError):
    """Raised when an agent execution exceeds configured step, tool call, or token budgets."""


class BudgetGuard:
    """Enforces deterministic ceilings on sequential steps, parallel tool calls, and tokens."""

    def __init__(
        self,
        *,
        max_steps: int = 8,
        max_tokens: int = 16_000,
        max_tool_calls: int | None = None,
    ) -> None:
        if max_steps <= 0:
            raise ValueError("max_steps must be positive.")
        if max_tokens <= 0:
            raise ValueError("max_tokens must be positive.")
        if max_tool_calls is not None and max_tool_calls <= 0:
            raise ValueError("max_tool_calls must be positive.")
        self.max_steps = max_steps
        self.max_tokens = max_tokens
        self.max_tool_calls = max_tool_calls

    def check_steps(self, current_steps: int, *, upcoming_steps: int = 1) -> None:
        """Raise BudgetExceededError if the next sequential stage(s) would exceed max_steps."""
        projected = current_steps + upcoming_steps
        if projected > self.max_steps:
            raise BudgetExceededError(
                f"Agent step budget exceeded: projected {projected} > limit {self.max_steps}."
            )

    def check_tool_calls(self, current_tool_calls: int, *, upcoming_tool_calls: int = 1) -> None:
        """Raise BudgetExceededError if tool invocations would exceed max_tool_calls."""
        if self.max_tool_calls is None:
            return
        projected = current_tool_calls + upcoming_tool_calls
        if projected > self.max_tool_calls:
            raise BudgetExceededError(
                f"Tool call budget exceeded: projected {projected} > limit {self.max_tool_calls}."
            )

    def check_tokens(self, usage_entries: Sequence[LLMUsage]) -> int:
        """Return total tokens consumed so far or raise if max_tokens is exceeded."""
        total = sum(entry.total_tokens for entry in usage_entries)
        if total > self.max_tokens:
            raise BudgetExceededError(
                f"Token budget exceeded: consumed {total} > limit {self.max_tokens}."
            )
        return total
