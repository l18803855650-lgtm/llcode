from __future__ import annotations

import json

from llcode.memory.store import MemoryStore, SemanticFact
from llcode.orchestrator.dag import SubTask, TaskStatus
from llcode.orchestrator.runlog import RunRecorder


def test_memory_store_writes_project_archive(tmp_path):
    store = MemoryStore(tmp_path / "memory")
    store.core.current_project = "demo"
    store.core.project_brief = "Demo project"
    store.save_core()

    store.add_episodic("demo", "hello", ["self"], "plan", "done", True)
    store.add_fact(SemanticFact(subject="demo", relation="tech", obj="python"))
    store.add_decision("demo", "choose stack", "Use CLI-first v0.2")

    project = store.project_archive_path("demo")
    assert (project / "PROFILE.md").exists()
    assert (project / "decisions.md").exists()
    assert (project / "episodic.jsonl").exists()
    assert (project / "semantic.jsonl").exists()


def test_run_recorder_writes_files(tmp_path):
    recorder = RunRecorder(tmp_path / "runs", run_id="run-1")
    tasks = [SubTask("t1", "plan", "plan", "claude", [])]
    recorder.write_plan(task="do thing", mode="plan", project="demo", tasks=tasks)
    recorder.event("started", task=tasks[0], message="hello")
    recorder.write_summary(task="do thing", mode="plan", project="demo", tasks=tasks)

    assert json.loads(recorder.plan_path.read_text(encoding="utf-8"))["run_id"] == "run-1"
    events = recorder.events_path.read_text(encoding="utf-8").strip().splitlines()
    assert events and json.loads(events[0])["type"] == "started"
    assert "Plan-only run" in recorder.summary_path.read_text(encoding="utf-8")
