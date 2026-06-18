"""Web-based approval queue for concurrent DAG runs."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Callable

from llcode.orchestrator.approval import ApprovalDecision, ApprovalPolicy


@dataclass
class WebApprovalManager:
    """Thread-safe approval queue redirected from ApprovalPolicy."""

    pending: list[dict] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    _counter: int = 0
    log: Callable[[str], None] | None = None

    def callback(self, sub_agent: str, task_desc: str) -> ApprovalDecision:
        event = threading.Event()
        with self.lock:
            self._counter += 1
            entry = {
                "id": self._counter,
                "active": True,
                "agent": sub_agent,
                "task_desc": task_desc,
                "event": event,
                "decision": None,
            }
            self.pending.append(entry)

        if self.log:
            self.log(f"⚠ 需要审批 #{entry['id']}: {sub_agent} → {task_desc[:80]}")

        event.wait()

        with self.lock:
            entry["active"] = False
            entry["event"] = None
            decision = entry["decision"] or ApprovalDecision(action="deny", reason="无响应")

        if self.log:
            self.log(f"👤 审批 #{entry['id']} 结果: {decision.action} ({decision.reason})")
        return decision

    def active_request(self) -> dict | None:
        with self.lock:
            for entry in self.pending:
                if entry["active"]:
                    return entry
        return None

    def resolve(self, action: str, reason: str, request_id: int | None = None) -> dict | None:
        with self.lock:
            for entry in self.pending:
                if entry["active"] and (request_id is None or entry["id"] == request_id):
                    entry["decision"] = ApprovalDecision(
                        action=action.strip(),
                        reason=reason.strip(),
                    )
                    entry["event"].set()
                    return entry
        return None

    def prune_done(self, keep: int = 20) -> None:
        with self.lock:
            done = [x for x in self.pending if not x["active"]]
            if len(done) > keep:
                self.pending[:] = [x for x in self.pending if x["active"]]
                self.pending.extend(done[-keep:])

    def install(self) -> None:
        ApprovalPolicy.web_callback = self.callback
