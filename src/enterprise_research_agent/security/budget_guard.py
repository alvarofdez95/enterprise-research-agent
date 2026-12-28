"""Operational budget guardrail preventing step loops, tool floods, and token Denial-of-Wallet."""

from collections.abc import Sequence

from enterprise_research_agent.schemas.llm import LLMUsage

# Minimum sequential orchestrator stages for one full research pass:
# router -> fuse_evidence -> synthesize -> validate_citations.
MIN_SEQUENTIAL_STEPS = 4


class BudgetExceededError(RuntimeError):
    """Raised when an agent execution exceeds configured step, tool call, or token budgets."""


class BudgetGuard:
    """Enforces deterministic ceilings on steps, tool calls, rounds, and tokens."""

    def __init__(
        self,
        *,
        max_steps: int = 8,
        max_tokens: int = 16_000,
        max_tool_calls: int | None = None,
        max_rounds: int = 2,
    ) -> None:
        if max_steps <= 0:
            raise ValueError("max_steps must be positive.")
        if max_tokens <= 0:
            raise ValueError("max_tokens must be positive.")
        if max_tool_calls is not None and max_tool_calls <= 0:
            raise ValueError("max_tool_calls must be positive.")
        if max_rounds <= 0:
            raise ValueError("max_rounds must be positive.")
        self.max_steps = max_steps
        self.max_tokens = max_tokens
        self.max_tool_calls = max_tool_calls
        self.max_rounds = max_rounds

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

    def check_rounds(self, current_round: int, *, upcoming_rounds: int = 1) -> None:
        """Raise BudgetExceededError if starting another research round exceeds max_rounds."""
        projected = current_round + upcoming_rounds
        if projected > self.max_rounds:
            raise BudgetExceededError(
                f"Research round budget exceeded: projected {projected} > limit {self.max_rounds}."
            )

    def check_tokens(self, usage_entries: Sequence[LLMUsage]) -> int:
        """Return total tokens consumed so far or raise if max_tokens is exceeded."""
        total = sum(entry.total_tokens for entry in usage_entries)
        if total > self.max_tokens:
            raise BudgetExceededError(
                f"Token budget exceeded: consumed {total} > limit {self.max_tokens}."
            )
        return total

    def remaining_tool_calls(self, current_tool_calls: int) -> int | None:
        """Return remaining tool-call headroom, or None when tool calls are unbounded."""
        if self.max_tool_calls is None:
            return None
        return max(0, self.max_tool_calls - current_tool_calls)

    def can_afford_next_round(
        self,
        *,
        current_round: int,
        current_steps: int,
        current_tool_calls: int,
        usage_entries: Sequence[LLMUsage],
        max_rounds_override: int | None = None,
        required_steps: int = MIN_SEQUENTIAL_STEPS,
        required_tool_calls: int = 1,
    ) -> tuple[bool, str | None]:
        """Check whether all budget ceilings permit starting another deep research round."""
        effective_max_rounds = (
            min(self.max_rounds, max_rounds_override)
            if max_rounds_override is not None
            else self.max_rounds
        )
        if current_round >= effective_max_rounds:
            return (
                False,
                f"max_rounds ceiling reached ({current_round}/{effective_max_rounds})",
            )
        if current_steps + required_steps > self.max_steps:
            return (
                False,
                f"step budget exhausted for another round "
                f"({current_steps} + {required_steps} > {self.max_steps})",
            )
        if (
            self.max_tool_calls is not None
            and current_tool_calls + required_tool_calls > self.max_tool_calls
        ):
            return (
                False,
                f"tool call budget exhausted for another round "
                f"({current_tool_calls} + {required_tool_calls} > {self.max_tool_calls})",
            )
        consumed_tokens = sum(entry.total_tokens for entry in usage_entries)
        if consumed_tokens >= self.max_tokens:
            return (
                False,
                f"token budget exhausted ({consumed_tokens}/{self.max_tokens})",
            )
        return (True, None)
