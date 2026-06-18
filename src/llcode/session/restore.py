"""Restore a persisted conversation onto a live MainAgent instance."""
from __future__ import annotations

from typing import TYPE_CHECKING

from .store import SessionStore

if TYPE_CHECKING:
    from llcode.orchestrator.main_agent import MainAgent


def restore_conversation(
    agent: MainAgent,
    store: SessionStore,
    conversation_id: str,
) -> bool:
    """Switch the agent to an existing conversation without creating orphans.

    Clears session-scoped approval state and in-flight cancel flags, but does
    not wipe history or allocate a new conversation row.
    """
    conv = store.get_conversation(conversation_id)
    if conv is None:
        return False

    agent.session_id = conv.session_id or conv.id
    agent.history = store.to_user_message_history(conversation_id)
    agent._conversation = conv  # noqa: SLF001
    agent.approval.reset_session()
    agent.cancel_event.clear()
    agent._last_user_message = ""  # noqa: SLF001
    return True
