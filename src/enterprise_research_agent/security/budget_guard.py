"""Operational budget guardrail preventing step loops and token Denial-of-Wallet."""

from collections.abc import Sequence

from enterprise_research_agent.schemas.llm import LLMUsage


class BudgetExceededError(RuntimeError):
    """Raised when an agent execution exceeds configured step or token budgets."""


class BudgetGuard:
    """Enforces deterministic ceilings on agent execution steps and cumulative token usage."""

    def __init__(self, *, max_steps: int = 8, max_tokens: int = 16_000) -> None:
        if max_steps <= 0:
            raise ValueError("max_steps must be positive.")
        if max_tokens <= 0:
            raise ValueError("max_tokens must be positive.")
        self.max_steps = max_steps
        self.max_tokens = max_tokens

    def check_steps(self, current_steps: int, *, upcoming_steps: int = 1) -> None:
        """Raise BudgetExceededError if the next node(s) would exceed max_steps."""
        projected = current_steps + upcoming_steps
        if projected > self.max_steps:
            raise BudgetExceededError(
                f"Agent step budget exceeded: projected {projected} > limit {self.max_steps}."
            )

    def check_tokens(self, usage_entries: Sequence[LLMUsage]) -> int:
        """Return total tokens consumed so far or raise if max_tokens is exceeded."""
        total = sum(entry.total_tokens for entry in usage_entries)
        if total > self.max_tokens:
            raise BudgetExceededError(
                f"Token budget exceeded: consumed {total} > limit {self.max_tokens}."
            )
        return total
