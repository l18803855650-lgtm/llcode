"""Tests for llcode.session — SQLite 会话持久化。"""
from __future__ import annotations

from pathlib import Path

import pytest

from llcode.session import SessionStore, Conversation, Message


def _store(tmp_path: Path) -> SessionStore:
    return SessionStore(tmp_path / "sessions.db")


# ── 会话 CRUD ──

def test_create_conversation(tmp_path):
    store = _store(tmp_path)
    conv = store.create_conversation()
    assert conv.id
    assert conv.created_at
    assert conv.title == ""
    assert conv.message_count == 0


def test_get_conversation(tmp_path):
    store = _store(tmp_path)
    c1 = store.create_conversation(title="test")
    c2 = store.get_conversation(c1.id)
    assert c2 is not None
    assert c2.id == c1.id
    assert c2.title == "test"


def test_get_nonexistent(tmp_path):
    store = _store(tmp_path)
    assert store.get_conversation("nonexistent") is None


def test_list_conversations(tmp_path):
    store = _store(tmp_path)
    store.create_conversation(title="first")
    store.create_conversation(title="second")
    convs = store.list_conversations()
    assert len(convs) == 2


def test_list_conversations_respects_limit(tmp_path):
    store = _store(tmp_path)
    for i in range(5):
        store.create_conversation(title=f"conv-{i}")
    convs = store.list_conversations(limit=3)
    assert len(convs) == 3


def test_update_conversation(tmp_path):
    store = _store(tmp_path)
    c = store.create_conversation(title="old")
    store.update_conversation(c.id, title="new")
    c2 = store.get_conversation(c.id)
    assert c2 is not None
    assert c2.title == "new"


def test_delete_conversation(tmp_path):
    store = _store(tmp_path)
    c = store.create_conversation()
    assert store.delete_conversation(c.id) is True
    assert store.get_conversation(c.id) is None
    assert store.delete_conversation("nonexistent") is False


# ── 消息 CRUD ──

def test_save_message(tmp_path):
    store = _store(tmp_path)
    c = store.create_conversation()
    msg = store.save_message(c.id, "user", "Hello")
    assert msg.id
    assert msg.role == "user"
    assert msg.content == "Hello"
    # 会话计数更新
    c2 = store.get_conversation(c.id)
    assert c2 is not None
    assert c2.message_count == 1


def test_get_messages(tmp_path):
    store = _store(tmp_path)
    c = store.create_conversation()
    store.save_message(c.id, "user", "Hi")
    store.save_message(c.id, "assistant", "Hello!")
    msgs = store.get_messages(c.id)
    assert len(msgs) == 2
    assert msgs[0].role == "user"
    assert msgs[1].role == "assistant"


def test_messages_ordered_by_time(tmp_path):
    store = _store(tmp_path)
    c = store.create_conversation()
    store.save_message(c.id, "user", "first")
    import time
    time.sleep(0.01)
    store.save_message(c.id, "user", "second")
    msgs = store.get_messages(c.id)
    assert msgs[0].content == "first"
    assert msgs[1].content == "second"


def test_save_message_with_tool_calls(tmp_path):
    store = _store(tmp_path)
    c = store.create_conversation()
    msg = store.save_message(c.id, "assistant", "",
                              tool_calls='[{"function":{"name":"test","arguments":"{}"}}]')
    assert msg.tool_calls is not None
    assert "test" in msg.tool_calls


def test_save_message_with_reasoning(tmp_path):
    store = _store(tmp_path)
    c = store.create_conversation()
    msg = store.save_message(c.id, "assistant", "reply",
                              reasoning="thinking process")
    assert msg.reasoning == "thinking process"


# ── 批量保存 ──

def test_save_messages_batch(tmp_path):
    store = _store(tmp_path)
    c = store.create_conversation()
    msgs_data = [
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": "Hi"},
    ]
    saved = store.save_messages_batch(c.id, msgs_data)
    assert len(saved) == 2
    assert saved[0].role == "user"
    c2 = store.get_conversation(c.id)
    assert c2 is not None
    assert c2.message_count == 2


# ── 清理 ──

def test_prune_old_conversations(tmp_path):
    store = _store(tmp_path)
    for i in range(5):
        c = store.create_conversation(title=f"conv-{i}")
        store.save_message(c.id, "user", f"msg-{i}")
    pruned = store.prune_old_conversations(max_keep=3)
    # 5 条 → 保留 3 条，应删除 2 条
    assert pruned == 2
    assert len(store.list_conversations()) == 3


def test_prune_skips_pinned(tmp_path):
    store = _store(tmp_path)
    for i in range(5):
        c = store.create_conversation(title=f"conv-{i}", pinned=(i == 0))
        store.save_message(c.id, "user", f"msg-{i}")
    # 只有 4 条未置顶, max_keep=2 → 应删 2 条
    pruned = store.prune_old_conversations(max_keep=2)
    convs = store.list_conversations()
    assert any(c.pinned for c in convs)  # 置顶的还在


# ── 消息数统计 ──

def test_count_messages(tmp_path):
    store = _store(tmp_path)
    c = store.create_conversation()
    assert store.count_messages(c.id) == 0
    store.save_message(c.id, "user", "Hello")
    assert store.count_messages(c.id) == 1


# ── 历史恢复 ──

def test_to_user_message_history(tmp_path):
    store = _store(tmp_path)
    c = store.create_conversation()
    store.save_message(c.id, "user", "Hello")
    store.save_message(c.id, "assistant", "Hi there")
    history = store.to_user_message_history(c.id)
    assert len(history) == 2
    assert history[0]["role"] == "user"
    assert history[1]["role"] == "assistant"


# ── 并发安全 ──

def test_concurrent_writes(tmp_path):
    """多个线程同时写不应崩溃。"""
    import threading
    store = _store(tmp_path)
    c = store.create_conversation()
    errors = []

    def writer(n):
        try:
            for i in range(10):
                store.save_message(c.id, "user", f"msg-{n}-{i}")
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(errors) == 0
    assert store.count_messages(c.id) == 50


# ── 持久化验证 ──

def test_persistence_across_restart(tmp_path):
    store = _store(tmp_path)
    c = store.create_conversation(title="persist-test")
    store.save_message(c.id, "user", "Hello")

    # 模拟重启: 用相同路径新建 store
    store2 = SessionStore(tmp_path / "sessions.db")
    c2 = store2.get_conversation(c.id)
    assert c2 is not None
    assert c2.title == "persist-test"
    msgs = store2.get_messages(c.id)
    assert len(msgs) == 1
    assert msgs[0].content == "Hello"