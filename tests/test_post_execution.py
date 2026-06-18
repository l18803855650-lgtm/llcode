"""Tests for post-DAG procedure learning integration."""
from __future__ import annotations

from pathlib import Path

from llcode.orchestrator.dag import ExecutionResult, SubTask, TaskStatus
from llcode.orchestrator.post_execution import learn_from_dag


class _FakeAgent:
    def __init__(self, root: Path):
        self._root = root

    def _get_procedure_store(self):
        from llcode.memory.procedure import ProcedureStore

        return ProcedureStore(self._root)


def test_learn_from_dag_appends_suggestion(tmp_path: Path):
    agent = _FakeAgent(tmp_path)
    tasks = [
        SubTask(id="t1", name="install", description="deps", agent="codex"),
        SubTask(id="t2", name="test", description="pytest", agent="codex", depends_on=["t1"]),
        SubTask(
            id="t3",
            name="deploy",
            description="prod",
            agent="claude",
            depends_on=["t2"],
        ),
    ]
    for task in tasks:
        task.status = TaskStatus.COMPLETED

    result = ExecutionResult(success=True, tasks=tasks, duration=1.0, summary="ok")
    suffix = learn_from_dag(agent, result)  # type: ignore[arg-type]
    assert "可复用" in suffix or "编排模式" in suffix


def test_learn_from_dag_skips_failed_run(tmp_path: Path):
    agent = _FakeAgent(tmp_path)
    result = ExecutionResult(success=False, tasks=[], duration=0.0, summary="fail")
    assert learn_from_dag(agent, result) == ""  # type: ignore[arg-type]
