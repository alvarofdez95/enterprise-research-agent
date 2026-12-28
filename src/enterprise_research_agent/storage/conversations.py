"""Tenant-isolated conversational memory for multi-turn follow-up research queries."""

import threading
from typing import Protocol, runtime_checkable

from enterprise_research_agent.schemas.research import ConversationTurn

__all__ = ["ConversationStore", "ConversationTurn", "InMemoryConversationStore"]


@runtime_checkable
class ConversationStore(Protocol):
    """Contract for tenant-scoped conversational memory keyed by conversation_id."""

    def get_history(
        self,
        conversation_id: str,
        *,
        tenant_id: str | None = None,
        max_turns: int = 5,
    ) -> list[ConversationTurn]:
        """Return up to max_turns most recent turns for (tenant_id, conversation_id)."""
        ...

    def append_turn(
        self,
        conversation_id: str,
        turn: ConversationTurn,
        *,
        tenant_id: str | None = None,
    ) -> None:
        """Append a completed research turn scoped strictly to (tenant_id, conversation_id)."""
        ...

    def clear_conversation(
        self,
        conversation_id: str,
        *,
        tenant_id: str | None = None,
    ) -> bool:
        """Delete a conversation's stored turns for the given tenant."""
        ...


class InMemoryConversationStore:
    """Thread-safe in-memory ConversationStore enforcing strict tenant isolation."""

    def __init__(self, *, max_stored_turns_per_conversation: int = 20) -> None:
        self._max_stored = max(1, max_stored_turns_per_conversation)
        self._lock = threading.Lock()
        self._conversations: dict[tuple[str | None, str], list[ConversationTurn]] = {}

    @staticmethod
    def _key(tenant_id: str | None, conversation_id: str) -> tuple[str | None, str]:
        return (tenant_id, conversation_id.strip())

    def get_history(
        self,
        conversation_id: str,
        *,
        tenant_id: str | None = None,
        max_turns: int = 5,
    ) -> list[ConversationTurn]:
        if not conversation_id.strip() or max_turns <= 0:
            return []
        with self._lock:
            turns = self._conversations.get(self._key(tenant_id, conversation_id), [])
            return list(turns[-max_turns:])

    def append_turn(
        self,
        conversation_id: str,
        turn: ConversationTurn,
        *,
        tenant_id: str | None = None,
    ) -> None:
        cleaned = conversation_id.strip()
        if not cleaned:
            return
        key = self._key(tenant_id, cleaned)
        with self._lock:
            history = self._conversations.setdefault(key, [])
            history.append(turn)
            if len(history) > self._max_stored:
                del history[: len(history) - self._max_stored]

    def clear_conversation(
        self,
        conversation_id: str,
        *,
        tenant_id: str | None = None,
    ) -> bool:
        with self._lock:
            return self._conversations.pop(self._key(tenant_id, conversation_id), None) is not None
