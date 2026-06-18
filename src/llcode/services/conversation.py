"""Conversation service facade."""
from __future__ import annotations

from llcode.session.restore import restore_conversation
from llcode.session.store import SessionStore

from .dto import conversation_dto, message_dto


class ConversationService:
    def __init__(self, store: SessionStore):
        self.store = store

    def list(self, limit: int = 50) -> list[dict]:
        return [conversation_dto(c) for c in self.store.list_conversations(limit=limit)]

    def create(self, *, project: str = "") -> dict:
        return conversation_dto(self.store.create_conversation(title="", project=project))

    def delete(self, conversation_id: str) -> bool:
        return self.store.delete_conversation(conversation_id)

    def messages(self, conversation_id: str, limit: int = 200) -> list[dict]:
        return [message_dto(m) for m in self.store.get_messages(conversation_id, limit=limit)]

    def restore(self, agent, conversation_id: str) -> bool:
        return restore_conversation(agent, self.store, conversation_id)
