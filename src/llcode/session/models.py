"""会话持久化数据模型。

Conversation: 一次会话（含标题、项目、模型等元信息）
Message: 一条消息（支持 tool_calls / reasoning 等扩展字段）
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field, asdict
from typing import Any


def _now_iso() -> str:
    import datetime
    return datetime.datetime.now().isoformat(timespec="seconds")


def new_id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass
class Conversation:
    """一次会话。"""
    id: str = ""
    title: str = ""               # 自动从首条用户消息截取
    created_at: str = ""
    updated_at: str = ""
    message_count: int = 0
    project: str = ""             # L1 当前项目
    session_id: str = ""          # 关联 MainAgent.session_id
    provider: str = ""            # LLM 提供商名
    model: str = ""               # 模型名
    backend: str = ""             # "llm" | "codex"
    pinned: bool = False          # 置顶

    def __post_init__(self):
        if not self.id:
            self.id = new_id()
        if not self.created_at:
            self.created_at = _now_iso()
        if not self.updated_at:
            self.updated_at = self.created_at


@dataclass
class Message:
    """会话中的一条消息。"""
    id: str = ""
    conversation_id: str = ""
    role: str = ""                   # user / assistant / system / tool
    content: str = ""
    tool_calls: str | None = None    # JSON 字符串
    reasoning: str | None = None     # 思考过程
    created_at: str = ""
    tokens: int = 0                  # 该消息的 token 数

    def __post_init__(self):
        if not self.id:
            self.id = new_id()
        if not self.created_at:
            self.created_at = _now_iso()


def conversation_to_dict(c: Conversation) -> dict[str, Any]:
    return asdict(c)


def message_to_dict(m: Message) -> dict[str, Any]:
    return asdict(m)