"""Approval service facade."""
from __future__ import annotations

from typing import Any

from .dto import approval_request_dto


class ApprovalService:
    def __init__(self, manager: Any):
        self.manager = manager

    def pending(self) -> dict:
        entry = self.manager.active_request()
        return approval_request_dto(entry) if entry else {"active": False}

    def resolve(self, action: str, reason: str, request_id: int | None = None) -> dict | None:
        return self.manager.resolve(action=action, reason=reason, request_id=request_id)
