"""Execution records and event sinks for chat/build runs."""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from llcode.config import PROJECT_ROOT

from .dto import task_dto


def _new_execution_id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass
class ExecutionRecord:
    execution_id: str = field(default_factory=_new_execution_id)
    status: str = "idle"
    task: str = ""
    mode: str = "chat"
    tasks: list[dict[str, Any]] = field(default_factory=list)
    logs: list[dict[str, Any]] = field(default_factory=list)
    reply: str = ""
    reasoning: str = ""
    error: str = ""
    run_id: str = ""
    started_at: float = 0.0
    phase: str = ""
    backend: str = ""
    context_tokens: int = 0
    cancel_requested: bool = False
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "execution_id": self.execution_id,
            "status": self.status,
            "task": self.task,
            "mode": self.mode,
            "tasks": self.tasks,
            "logs": self.logs,
            "reply": self.reply,
            "reasoning": self.reasoning,
            "error": self.error,
            "run_id": self.run_id,
            "started_at": self.started_at,
            "phase": self.phase,
            "backend": self.backend,
            "context_tokens": self.context_tokens,
            "cancel_requested": self.cancel_requested,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ExecutionRecord":
        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        kwargs = {k: v for k, v in data.items() if k in known}
        rec = cls(**kwargs)
        if rec.status == "running":
            rec.status = "failed"
            rec.error = rec.error or "进程已重启，运行态已失效"
        return rec


class ExecutionService:
    """In-memory execution manager keyed by execution_id."""

    def __init__(self, store_dir: str | Path | None = None, *, load_existing: bool = True):
        self.store_dir = Path(store_dir) if store_dir else PROJECT_ROOT / "data" / "executions"
        self.store_dir.mkdir(parents=True, exist_ok=True)
        self._records: dict[str, ExecutionRecord] = {}
        self._active_id: str = ""
        if load_existing:
            self._load_existing()

    def start(self, task: str, mode: str) -> ExecutionRecord:
        rec = ExecutionRecord(
            status="running",
            task=task,
            mode=mode,
            started_at=time.time(),
            updated_at=time.time(),
            phase="启动中...",
        )
        self._records[rec.execution_id] = rec
        self._active_id = rec.execution_id
        self._save(rec)
        return rec

    def active(self) -> ExecutionRecord:
        if self._active_id and self._active_id in self._records:
            return self._records[self._active_id]
        rec = ExecutionRecord()
        self._records[rec.execution_id] = rec
        self._active_id = rec.execution_id
        self._save(rec)
        return rec

    def get(self, execution_id: str) -> ExecutionRecord | None:
        return self._records.get(execution_id)

    def log(self, execution_id: str, text: str) -> None:
        rec = self._records.get(execution_id)
        if rec is None:
            return
        rec.logs.append({"timestamp": time.strftime("%H:%M:%S"), "text": text})
        rec.updated_at = time.time()
        self._save(rec)

    def cancel(self, execution_id: str) -> bool:
        rec = self._records.get(execution_id)
        if rec is None:
            return False
        rec.cancel_requested = True
        rec.status = "cancelled" if rec.status == "running" else rec.status
        rec.error = rec.error or "已被用户打断"
        rec.updated_at = time.time()
        self._save(rec)
        return True

    def touch(self, execution_id: str) -> None:
        rec = self._records.get(execution_id)
        if rec is None:
            return
        rec.updated_at = time.time()
        self._save(rec)

    def complete(self, execution_id: str, *, status: str, reply: str = "", error: str = "") -> None:
        rec = self._records.get(execution_id)
        if rec is None:
            return
        rec.status = status
        if reply:
            rec.reply = reply
        if error:
            rec.error = error
        rec.updated_at = time.time()
        self._save(rec)

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = sorted(
            self._records.values(),
            key=lambda r: r.updated_at or r.started_at,
            reverse=True,
        )
        return [r.to_dict() for r in rows[:limit]]

    def _path(self, execution_id: str) -> Path:
        return self.store_dir / f"{execution_id}.json"

    def _save(self, rec: ExecutionRecord) -> None:
        rec.updated_at = rec.updated_at or time.time()
        self._path(rec.execution_id).write_text(
            json.dumps(rec.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _load_existing(self) -> None:
        for path in sorted(self.store_dir.glob("*.json"))[-200:]:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                rec = ExecutionRecord.from_dict(data)
                self._records[rec.execution_id] = rec
            except Exception:
                continue
        if self._records:
            latest = max(self._records.values(), key=lambda r: r.updated_at or r.started_at)
            self._active_id = latest.execution_id


class ExecutionEventSink:
    """Observer passed into DAG/PlanRunner flows to mirror task state."""

    def __init__(self, service: ExecutionService, execution_id: str):
        self.service = service
        self.execution_id = execution_id

    @property
    def record(self) -> ExecutionRecord:
        rec = self.service.get(self.execution_id)
        if rec is None:
            raise KeyError(self.execution_id)
        return rec

    def set_tasks(self, tasks) -> None:
        self.record.tasks = [task_dto(t) for t in tasks]
        self.record.updated_at = time.time()
        self.service.touch(self.execution_id)

    def on_event(self, event_type: str, subtask) -> None:
        rec = self.record
        if not rec.tasks:
            rec.tasks = [task_dto(subtask)]
        found = False
        for row in rec.tasks:
            if row["id"] == subtask.id:
                row.update(task_dto(subtask))
                found = True
                break
        if not found:
            rec.tasks.append(task_dto(subtask))
        icons = {
            "started": ">",
            "completed": "[OK]",
            "failed": "[FAIL]",
            "skipped": "[SKIP]",
            "retrying": "[RETRY]",
            "fallback": "[FALLBACK]",
        }
        msg = f"{icons.get(event_type, '*')} [{subtask.agent}] {subtask.name}: {event_type.upper()}"
        if subtask.error and event_type in ("failed", "skipped"):
            msg += f" - {subtask.error[:160]}"
        self.service.log(self.execution_id, msg)
        if event_type == "started":
            rec.phase = f"正在调用子 agent: {subtask.agent} · {subtask.name}"
        rec.updated_at = time.time()
        self.service.touch(self.execution_id)
