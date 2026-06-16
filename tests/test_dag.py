from __future__ import annotations

from llcode.agents.runner import AgentRunResult
from llcode.orchestrator.dag import SubTask, execute_plan


def test_execute_plan_handles_dependencies_and_skips():
    tasks = [
        SubTask("t1", "plan", "plan", "claude", []),
        SubTask("t2", "build", "build", "codex", ["t1"]),
        SubTask("t3", "review", "review", "claude", ["t2"]),
    ]

    def runner(agent: str, task: str, context: str | None):
        if agent == "claude" and "plan" in task:
            return AgentRunResult(agent=agent, success=True, summary="planned")
        if agent == "codex":
            return AgentRunResult(agent=agent, success=False, summary="", error="boom")
        return AgentRunResult(agent=agent, success=True, summary="reviewed")

    result = execute_plan(tasks, runner, max_concurrency=2)

    assert result.success is False
    assert tasks[0].status.value == "completed"
    assert tasks[1].status.value == "failed"
    assert tasks[2].status.value == "skipped"
