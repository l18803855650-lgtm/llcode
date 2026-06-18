"""Tests for session restore helper."""
from __future__ import annotations

from pathlib import Path

import pytest

from llcode.agents.detector import AgentInfo
from llcode.config import Config
from llcode.memory import MemoryStore
from llcode.orchestrator.main_agent import MainAgent
from llcode.session import SessionStore, restore_conversation


def _codex_ready() -> dict[str, AgentInfo]:
    return {
        "codex": AgentInfo(
            name="codex",
            found=True,
            path="codex",
            version="test",
            non_interactive_ok=True,
            status="ready",
        )
    }


@pytest.fixture
def session_store(tmp_path: Path) -> SessionStore:
    return SessionStore(tmp_path / "sessions.db")


def test_restore_conversation_keeps_history(session_store, tmp_path):
    """Restoring a conversation must not allocate a new conversation row."""
    cfg = Config()
    cfg.memory.root = str(tmp_path / "memory")
    memory = MemoryStore(cfg.memory_root_path)
    agent = MainAgent(cfg, memory, _codex_ready(), session_store=session_store)

    conv = session_store.create_conversation(session_id="sess-1", title="demo")
    session_store.save_message(conv.id, "user", "hello")
    session_store.save_message(conv.id, "assistant", "hi there")

    agent.reset_session()
    conv_count_after_reset = len(session_store.list_conversations(limit=100))

    ok = restore_conversation(agent, session_store, conv.id)
    assert ok is True
    assert agent.session_id == "sess-1"
    assert len(agent.history) == 2
    assert agent.history[0]["content"] == "hello"
    assert agent._conversation.id == conv.id  # noqa: SLF001
    assert len(session_store.list_conversations(limit=100)) == conv_count_after_reset


def test_restore_conversation_missing_returns_false(session_store, tmp_path):
    cfg = Config()
    cfg.memory.root = str(tmp_path / "memory")
    memory = MemoryStore(cfg.memory_root_path)
    agent = MainAgent(cfg, memory, _codex_ready(), session_store=session_store)
    assert restore_conversation(agent, session_store, "missing-id") is False
