"""Memory and procedure facade."""
from __future__ import annotations

from dataclasses import asdict
from typing import Any

from llcode.memory import MemoryStore
from llcode.memory.procedure import ProcedureStore


class MemoryService:
    def __init__(self, memory: MemoryStore):
        self.memory = memory

    def snapshot(self) -> dict[str, Any]:
        facts = self.memory._load_all_facts()  # noqa: SLF001
        events = self.memory._load_all_episodic()  # noqa: SLF001
        procedures = ProcedureStore(self.memory.root).list_all()
        return {
            "core": {
                "user_profile": self.memory.core.user_profile,
                "current_project": self.memory.core.current_project,
                "project_brief": self.memory.core.project_brief,
                "pinned_facts": self.memory.core.pinned_facts,
            },
            "facts": [
                {
                    "subject": f.subject,
                    "relation": f.relation,
                    "obj": f.obj,
                    "created_at": f.created_at,
                }
                for f in facts
            ],
            "events": [
                {
                    "id": e.id,
                    "timestamp": e.timestamp,
                    "project": e.project,
                    "user_message": e.user_message,
                    "agents": e.agents,
                    "action": e.action,
                    "result": e.result,
                    "success": e.success,
                    "session": getattr(e, "session", ""),
                }
                for e in events[-60:]
            ],
            "procedures": [
                {
                    "name": p.name,
                    "description": p.description,
                    "steps": [{"id": s.id, "agent": s.agent, "task": s.task} for s in p.steps],
                    "tags": p.tags,
                    "usage": p.usage_count,
                }
                for p in procedures
            ],
        }

    def recall(self, query: str, project: str | None, top_k: int) -> dict[str, Any]:
        r = self.memory.recall(query, project, top_k)
        return {
            "core_text": r.get("core_text", ""),
            "facts": [asdict(f) for f in r.get("facts", [])],
            "events": [asdict(e) for e in r.get("events", [])],
        }
