"""Frontend-facing DTO builders.

These helpers keep API response shapes stable even while internal dataclasses
and stores continue to evolve.
"""
from __future__ import annotations

from typing import Any


def provider_dto(provider, *, active: bool = False, key_masked: str = "",
                 reasoning_levels: list[str] | None = None,
                 legacy: bool = False) -> dict[str, Any]:
    return {
        "name": provider.name,
        "base_url": provider.base_url,
        "model": provider.model,
        "max_tokens": getattr(provider, "max_tokens", 0),
        "is_real_key": provider.is_real_key,
        "active": active,
        "key_masked": key_masked,
        "reasoning_levels": reasoning_levels or [],
        "legacy": legacy,
    }


def agent_dto(info) -> dict[str, Any]:
    return info.to_dict() if hasattr(info, "to_dict") else dict(info)


def task_dto(task) -> dict[str, Any]:
    status = getattr(task, "status", "")
    return {
        "id": task.id,
        "name": task.name,
        "description": task.description,
        "agent": task.agent,
        "depends_on": list(task.depends_on),
        "status": getattr(status, "value", status),
        "max_retries": task.max_retries,
        "fallback_agent": task.fallback_agent,
        "retry_count": task.retry_count,
        "error": task.error,
    }


def conversation_dto(conversation) -> dict[str, Any]:
    return {
        "id": conversation.id,
        "conversation_id": conversation.id,
        "title": conversation.title or "(新会话)",
        "created_at": conversation.created_at,
        "updated_at": conversation.updated_at,
        "message_count": conversation.message_count,
        "project": conversation.project,
        "session_id": conversation.session_id,
        "provider": conversation.provider,
        "model": conversation.model,
        "backend": conversation.backend,
        "pinned": conversation.pinned,
    }


def message_dto(message) -> dict[str, Any]:
    return {
        "id": message.id,
        "message_id": message.id,
        "conversation_id": message.conversation_id,
        "role": message.role,
        "content": message.content,
        "tool_calls": message.tool_calls,
        "reasoning": message.reasoning,
        "created_at": message.created_at,
        "tokens": message.tokens,
    }


def approval_request_dto(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "active": True,
        "id": entry["id"],
        "agent": entry["agent"],
        "task_desc": entry["task_desc"],
    }
