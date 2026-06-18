"""会话持久化 SQLite 存储。

数据文件: data/sessions.db (与 memory/ 同级)
Schema 迁移: session/migrations/

核心接口:
  - create_conversation() -> Conversation
  - save_message(conv_id, msg) -> Message
  - list_conversations(limit=50) -> [Conversation]
  - get_messages(conv_id) -> [Message]
  - get_conversation(conv_id) -> Conversation | None
  - delete_conversation(conv_id)
  - update_conversation(conv_id, **kwargs)
  - prune_old_conversations(max_keep=200)  # 防无限增长
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
from pathlib import Path
from typing import Any

from .models import (
    Conversation,
    Message,
    conversation_to_dict,
    message_to_dict,
    new_id,
    _now_iso,
)

logger = logging.getLogger(__name__)

# 每页消息数
MESSAGES_PER_PAGE = 200

# 保留的最大会话数 (超出自动清理最旧的)
MAX_CONVERSATIONS = 200

# 每条消息保存的最大长度 (防止工具调用结果撑爆)
MAX_CONTENT_LEN = 20000


class SessionStore:
    """线程安全的 SQLite 会话存储。"""

    def __init__(self, db_path: str | Path):
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    # ── 内部 ──

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        """创建表结构 (幂等)。"""
        with self._lock:
            conn = self._conn()
            try:
                conn.executescript("""
                CREATE TABLE IF NOT EXISTS conversations (
                    id          TEXT PRIMARY KEY,
                    title       TEXT NOT NULL DEFAULT '',
                    created_at  TEXT NOT NULL,
                    updated_at  TEXT NOT NULL,
                    message_count INTEGER NOT NULL DEFAULT 0,
                    project     TEXT NOT NULL DEFAULT '',
                    session_id  TEXT NOT NULL DEFAULT '',
                    provider    TEXT NOT NULL DEFAULT '',
                    model       TEXT NOT NULL DEFAULT '',
                    backend     TEXT NOT NULL DEFAULT '',
                    pinned      INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id               TEXT PRIMARY KEY,
                    conversation_id  TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    role             TEXT NOT NULL,
                    content          TEXT NOT NULL DEFAULT '',
                    tool_calls       TEXT,
                    reasoning        TEXT,
                    created_at       TEXT NOT NULL,
                    tokens           INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_messages_conv
                    ON messages(conversation_id, created_at);
                CREATE INDEX IF NOT EXISTS idx_conversations_updated
                    ON conversations(updated_at DESC);
                """)
                conn.commit()
            finally:
                conn.close()

    # ── 会话 CRUD ──

    def create_conversation(
        self,
        *,
        title: str = "",
        project: str = "",
        session_id: str = "",
        provider: str = "",
        model: str = "",
        backend: str = "",
        pinned: bool = False,
    ) -> Conversation:
        """创建新会话。"""
        conv = Conversation(
            title=title,
            project=project,
            session_id=session_id,
            provider=provider,
            model=model,
            backend=backend,
            pinned=pinned,
        )
        with self._lock:
            conn = self._conn()
            try:
                conn.execute(
                    """INSERT INTO conversations
                       (id, title, created_at, updated_at, message_count,
                        project, session_id, provider, model, backend, pinned)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (conv.id, conv.title, conv.created_at, conv.updated_at,
                     conv.message_count, conv.project, conv.session_id,
                     conv.provider, conv.model, conv.backend,
                     1 if conv.pinned else 0),
                )
                conn.commit()
            finally:
                conn.close()
        return conv

    def get_conversation(self, conv_id: str) -> Conversation | None:
        """按 ID 获取会话。"""
        with self._lock:
            conn = self._conn()
            try:
                row = conn.execute(
                    "SELECT * FROM conversations WHERE id = ?", (conv_id,)
                ).fetchone()
                return self._row_to_conversation(row) if row else None
            finally:
                conn.close()

    def list_conversations(self, limit: int = 50) -> list[Conversation]:
        """列出最近会话，按 updated_at 降序。"""
        with self._lock:
            conn = self._conn()
            try:
                rows = conn.execute(
                    "SELECT * FROM conversations ORDER BY pinned DESC, updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
                return [self._row_to_conversation(r) for r in rows]
            finally:
                conn.close()

    def update_conversation(self, conv_id: str, **kwargs: Any) -> None:
        """更新会话字段。"""
        allowed = {"title", "project", "session_id", "provider", "model",
                   "backend", "pinned", "message_count", "updated_at"}
        updates = {k: v for k, v in kwargs.items() if k in allowed}
        if not updates:
            return
        if "updated_at" not in updates:
            updates["updated_at"] = _now_iso()
        sets = ", ".join(f"{k} = ?" for k in updates)
        vals = list(updates.values()) + [conv_id]
        with self._lock:
            conn = self._conn()
            try:
                conn.execute(
                    f"UPDATE conversations SET {sets} WHERE id = ?", vals
                )
                conn.commit()
            finally:
                conn.close()

    def delete_conversation(self, conv_id: str) -> bool:
        """删除会话及其所有消息。"""
        with self._lock:
            conn = self._conn()
            try:
                conn.execute("DELETE FROM messages WHERE conversation_id = ?", (conv_id,))
                cur = conn.execute("DELETE FROM conversations WHERE id = ?", (conv_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def prune_old_conversations(self, max_keep: int = MAX_CONVERSATIONS) -> int:
        """超出 max_keep 时自动清理最旧的未置顶会话。返回删除数。"""
        with self._lock:
            conn = self._conn()
            try:
                count = conn.execute(
                    "SELECT COUNT(*) FROM conversations WHERE pinned = 0"
                ).fetchone()[0]
                if count <= max_keep:
                    return 0
                excess = count - max_keep
                ids = [
                    r["id"] for r in conn.execute(
                        "SELECT id FROM conversations WHERE pinned = 0 ORDER BY updated_at ASC LIMIT ?",
                        (excess,),
                    ).fetchall()
                ]
                for cid in ids:
                    conn.execute("DELETE FROM messages WHERE conversation_id = ?", (cid,))
                    conn.execute("DELETE FROM conversations WHERE id = ?", (cid,))
                conn.commit()
                return len(ids)
            finally:
                conn.close()

    # ── 消息 CRUD ──

    def save_message(self, conversation_id: str, role: str, content: str,
                     *, tool_calls: str | None = None,
                     reasoning: str | None = None,
                     tokens: int = 0) -> Message:
        """保存一条消息并更新会话计数。"""
        msg = Message(
            conversation_id=conversation_id,
            role=role,
            content=content[:MAX_CONTENT_LEN],
            tool_calls=tool_calls[:MAX_CONTENT_LEN] if tool_calls else None,
            reasoning=reasoning[:MAX_CONTENT_LEN] if reasoning else None,
            tokens=tokens,
        )
        with self._lock:
            conn = self._conn()
            try:
                conn.execute(
                    """INSERT INTO messages
                       (id, conversation_id, role, content, tool_calls,
                        reasoning, created_at, tokens)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (msg.id, msg.conversation_id, msg.role, msg.content,
                     msg.tool_calls, msg.reasoning, msg.created_at, msg.tokens),
                )
                conn.execute(
                    "UPDATE conversations SET message_count = message_count + 1, updated_at = ? WHERE id = ?",
                    (_now_iso(), conversation_id),
                )
                conn.commit()
            finally:
                conn.close()
        return msg

    def save_messages_batch(self, conversation_id: str,
                            messages: list[dict[str, Any]]) -> list[Message]:
        """批量保存多条消息。"""
        if not messages:
            return []
        saved = []
        now = _now_iso()
        with self._lock:
            conn = self._conn()
            try:
                for m in messages:
                    msg = Message(
                        conversation_id=conversation_id,
                        role=m.get("role", "user"),
                        content=(m.get("content") or "")[:MAX_CONTENT_LEN],
                        tool_calls=json.dumps(m.get("tool_calls"))[:MAX_CONTENT_LEN]
                            if m.get("tool_calls") else None,
                        tokens=m.get("tokens", 0),
                    )
                    conn.execute(
                        """INSERT INTO messages
                           (id, conversation_id, role, content, tool_calls,
                            reasoning, created_at, tokens)
                           VALUES (?,?,?,?,?,?,?,?)""",
                        (msg.id, msg.conversation_id, msg.role, msg.content,
                         msg.tool_calls, msg.reasoning, msg.created_at, msg.tokens),
                    )
                    saved.append(msg)
                conn.execute(
                    "UPDATE conversations SET message_count = message_count + ?, updated_at = ? WHERE id = ?",
                    (len(messages), now, conversation_id),
                )
                conn.commit()
            finally:
                conn.close()
        return saved

    def get_messages(self, conversation_id: str,
                     limit: int = MESSAGES_PER_PAGE) -> list[Message]:
        """获取会话的消息列表，按时间升序。"""
        with self._lock:
            conn = self._conn()
            try:
                rows = conn.execute(
                    "SELECT * FROM messages WHERE conversation_id = ? ORDER BY created_at ASC LIMIT ?",
                    (conversation_id, limit),
                ).fetchall()
                return [self._row_to_message(r) for r in rows]
            finally:
                conn.close()

    def count_messages(self, conversation_id: str) -> int:
        """消息总数。"""
        with self._lock:
            conn = self._conn()
            try:
                return conn.execute(
                    "SELECT COUNT(*) FROM messages WHERE conversation_id = ?",
                    (conversation_id,),
                ).fetchone()[0]
            finally:
                conn.close()

    # ── 辅助方法 ──

    @staticmethod
    def _row_to_conversation(row: sqlite3.Row) -> Conversation:
        return Conversation(
            id=row["id"],
            title=row["title"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            message_count=row["message_count"],
            project=row["project"],
            session_id=row["session_id"],
            provider=row["provider"],
            model=row["model"],
            backend=row["backend"],
            pinned=bool(row["pinned"]),
        )

    @staticmethod
    def _row_to_message(row: sqlite3.Row) -> Message:
        return Message(
            id=row["id"],
            conversation_id=row["conversation_id"],
            role=row["role"],
            content=row["content"],
            tool_calls=row["tool_calls"],
            reasoning=row["reasoning"],
            created_at=row["created_at"],
            tokens=row["tokens"],
        )

    def to_user_message_history(self, conv_id: str) -> list[dict[str, Any]]:
        """把消息转换为 MainAgent 兼容的 history 列表。"""
        msgs = self.get_messages(conv_id)
        history = []
        for m in msgs:
            entry: dict[str, Any] = {"role": m.role, "content": m.content or ""}
            if m.tool_calls:
                try:
                    entry["tool_calls"] = json.loads(m.tool_calls)
                except (json.JSONDecodeError, TypeError):
                    pass
            history.append(entry)
        return history