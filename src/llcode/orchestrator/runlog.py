"""Run tracing for CLI-first LLCode workflows."""
from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .dag import ExecutionResult, SubTask

EVENT_TYPES = {"started", "output", "completed", "failed", "skipped"}


def new_run_id() -> str:
    return dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")


def log_agent_call(runs_root, *, agent: str, task: str, success: bool,
                   elapsed: float = 0.0, error: str = "", summary: str = "",
                   output: str = "", project: str = "") -> None:
    """把一次子 agent 调用追加到 <runs_root>/agent_calls.jsonl (结构化状态/日志)。"""
    from ..config import PROJECT_ROOT
    root = Path(runs_root)
    if not root.is_absolute():
        root = PROJECT_ROOT / root
    root.mkdir(parents=True, exist_ok=True)
    rec = {
        "timestamp": dt.datetime.now().isoformat(timespec="seconds"),
        "agent": agent,
        "project": project,
        "status": "completed" if success else "failed",
        "success": success,
        "elapsed": round(float(elapsed), 2),
        "task": task[:600],
        "summary": summary[:600],
        "error": error[:600],
        "output_tail": (output or "")[-1200:],
    }
    with (root / "agent_calls.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def safe_project_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.\-\u4e00-\u9fff]+", "-", name.strip())
    return cleaned.strip("-") or "global"


class RunRecorder:
    """Writes plan.json, events.jsonl, and summary.md for one run."""

    def __init__(self, runs_root: Path, run_id: str | None = None):
        self.run_id = run_id or new_run_id()
        self.path = runs_root / self.run_id
        self.path.mkdir(parents=True, exist_ok=False)
        self.events_path = self.path / "events.jsonl"
        self.plan_path = self.path / "plan.json"
        self.summary_path = self.path / "summary.md"

    def write_plan(self, *, task: str, mode: str, project: str, tasks: list[SubTask]) -> None:
        data = {
            "run_id": self.run_id,
            "task": task,
            "mode": mode,
            "project": project,
            "tasks": [subtask_to_dict(t) for t in tasks],
        }
        self.plan_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def event(self, event_type: str, *, task: SubTask | None = None, message: str = "", **extra: Any) -> None:
        if event_type not in EVENT_TYPES:
            raise ValueError(f"unknown event type: {event_type}")
        payload: dict[str, Any] = {
            "type": event_type,
            "timestamp": dt.datetime.now().isoformat(timespec="seconds"),
            "message": message,
        }
        if task:
            payload.update(
                {
                    "task_id": task.id,
                    "task_name": task.name,
                    "agent": task.agent,
                    "status": task.status.value if hasattr(task.status, "value") else str(task.status),
                }
            )
        payload.update(extra)
        with self.events_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")

    def write_summary(
        self,
        *,
        task: str,
        mode: str,
        project: str,
        tasks: list[SubTask],
        result: ExecutionResult | None = None,
    ) -> None:
        lines = [
            f"# LLCode Run {self.run_id}",
            "",
            f"- Project: {project}",
            f"- Mode: {mode}",
            f"- Task: {task}",
            "",
            "## Plan",
        ]
        for t in tasks:
            deps = ", ".join(t.depends_on) if t.depends_on else "-"
            lines.append(f"- `{t.id}` [{t.agent}] {t.name} (depends: {deps})")
        if result:
            lines.extend(["", "## Result", result.summary, ""])
            for t in result.tasks:
                status = t.status.value if hasattr(t.status, "value") else str(t.status)
                line = f"- `{t.id}` {status}: {t.name}"
                if t.error:
                    line += f" - {t.error}"
                elif t.result:
                    line += f" - {t.result.summary[:200]}"
                lines.append(line)
        else:
            lines.extend(["", "## Result", "Plan-only run. No sub-agents were executed."])
        self.summary_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def subtask_to_dict(task: SubTask) -> dict[str, Any]:
    data = asdict(task)
    data["status"] = task.status.value if hasattr(task.status, "value") else str(task.status)
    if task.result:
        data["result"] = asdict(task.result)
    return data
