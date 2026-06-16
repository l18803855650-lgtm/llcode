from __future__ import annotations

from llcode.agents.runner import AgentRunResult
from llcode.orchestrator.dag import SubTask, TaskStatus, execute_plan, _run_one


# ---------- 基础 DAG 执行 ----------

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
    assert tasks[0].status == TaskStatus.COMPLETED
    assert tasks[1].status == TaskStatus.FAILED
    assert tasks[2].status == TaskStatus.SKIPPED


# ---------- 重试逻辑 ----------

def test_retry_same_agent_on_failure():
    """max_retries=3 时, 同一 agent 最多尝试 3 次。"""
    call_count = 0

    def runner(agent: str, task: str, context: str | None):
        nonlocal call_count
        call_count += 1
        # 前 2 次失败, 第 3 次成功
        if call_count < 3:
            return AgentRunResult(agent=agent, success=False, summary="", error=f"fail-{call_count}")
        return AgentRunResult(agent=agent, success=True, summary="ok")

    tasks = [
        SubTask("t1", "build", "build", "codex", [], max_retries=3),
    ]

    result = execute_plan(tasks, runner)

    assert result.success is True
    assert tasks[0].status == TaskStatus.COMPLETED
    assert tasks[0].retry_count == 2  # 第 3 次才成功, retry_count=2 (0-indexed attempts)
    assert call_count == 3


def test_retry_exhausted_then_fail():
    """max_retries=2 时, 2 次都失败 → FAILED。"""
    def runner(agent: str, task: str, context: str | None):
        return AgentRunResult(agent=agent, success=False, summary="", error="always fail")

    tasks = [
        SubTask("t1", "build", "build", "codex", [], max_retries=2),
    ]

    result = execute_plan(tasks, runner)

    assert result.success is False
    assert tasks[0].status == TaskStatus.FAILED
    assert tasks[0].retry_count == 2


def test_default_no_retry():
    """默认 max_retries=1, 失败一次就 FAILED。"""
    call_count = 0

    def runner(agent: str, task: str, context: str | None):
        nonlocal call_count
        call_count += 1
        return AgentRunResult(agent=agent, success=False, summary="", error="fail")

    tasks = [
        SubTask("t1", "build", "build", "codex", []),  # max_retries 默认 1
    ]

    result = execute_plan(tasks, runner)

    assert result.success is False
    assert tasks[0].status == TaskStatus.FAILED
    assert call_count == 1  # 只调用一次


# ---------- Fallback Agent 逻辑 ----------

def test_fallback_agent_on_all_retries_exhausted():
    """重试耗尽后自动换 fallback_agent。"""
    call_log: list[str] = []

    def runner(agent: str, task: str, context: str | None):
        call_log.append(agent)
        if agent == "codex":
            return AgentRunResult(agent=agent, success=False, summary="", error="codex fail")
        if agent == "claude":
            return AgentRunResult(agent=agent, success=True, summary="claude ok")

        return AgentRunResult(agent=agent, success=False, summary="", error="unknown")

    tasks = [
        SubTask("t1", "build", "build", "codex", [], max_retries=2, fallback_agent="claude"),
    ]

    result = execute_plan(tasks, runner)

    assert result.success is True
    assert tasks[0].status == TaskStatus.COMPLETED
    assert tasks[0].agent == "claude"  # 最终成功的 agent
    assert "codex" in tasks[0].tried_agents
    assert "claude" in tasks[0].tried_agents
    # codex 被调用 2 次 (max_retries=2), 然后 claude 1 次
    assert call_log == ["codex", "codex", "claude"]


def test_fallback_agent_also_fails():
    """fallback_agent 也失败 → 最终 FAILED。"""
    def runner(agent: str, task: str, context: str | None):
        return AgentRunResult(agent=agent, success=False, summary="", error=f"{agent} fail")

    tasks = [
        SubTask("t1", "build", "build", "codex", [], max_retries=1, fallback_agent="claude"),
    ]

    result = execute_plan(tasks, runner)

    assert result.success is False
    assert tasks[0].status == TaskStatus.FAILED
    assert "codex" in tasks[0].tried_agents
    assert "claude" in tasks[0].tried_agents


def test_fallback_agent_with_retry():
    """fallback_agent 也可以重试 (max_retries > 1 时, fallback 只试 1 次)。"""
    call_log: list[str] = []

    def runner(agent: str, task: str, context: str | None):
        call_log.append(agent)
        if agent == "claude":
            return AgentRunResult(agent=agent, success=True, summary="claude ok")
        return AgentRunResult(agent=agent, success=False, summary="", error="fail")

    tasks = [
        SubTask("t1", "build", "build", "codex", [], max_retries=2, fallback_agent="claude"),
    ]

    result = execute_plan(tasks, runner)

    assert result.success is True
    # codex 重试 2 次, 然后 claude 1 次
    assert call_log == ["codex", "codex", "claude"]


def test_no_fallback_agent():
    """没有 fallback_agent, 重试耗尽就 FAILED。"""
    def runner(agent: str, task: str, context: str | None):
        return AgentRunResult(agent=agent, success=False, summary="", error="fail")

    tasks = [
        SubTask("t1", "build", "build", "codex", [], max_retries=3, fallback_agent=""),
    ]

    result = execute_plan(tasks, runner)

    assert result.success is False
    assert tasks[0].status == TaskStatus.FAILED
    assert tasks[0].tried_agents == ["codex"]  # 只试过 codex


# ---------- 依赖 + 重试交互 ----------

def test_dependency_skipped_when_upstream_retries_exhausted():
    """上游重试耗尽失败 → 下游被跳过。"""
    def runner(agent: str, task: str, context: str | None):
        if agent == "codex":
            return AgentRunResult(agent=agent, success=False, summary="", error="codex fail")
        return AgentRunResult(agent=agent, success=True, summary="ok")

    tasks = [
        SubTask("t1", "build", "build", "codex", [], max_retries=2),
        SubTask("t2", "test", "test", "claude", ["t1"]),
    ]

    result = execute_plan(tasks, runner)

    assert result.success is False
    assert tasks[0].status == TaskStatus.FAILED
    assert tasks[1].status == TaskStatus.SKIPPED


def test_dependency_succeeds_after_retry():
    """上游重试成功 → 下游正常执行。"""
    codex_calls = 0

    def runner(agent: str, task: str, context: str | None):
        nonlocal codex_calls
        if agent == "codex":
            codex_calls += 1
            if codex_calls < 2:
                return AgentRunResult(agent=agent, success=False, summary="", error="fail")
            return AgentRunResult(agent=agent, success=True, summary="build ok")
        return AgentRunResult(agent=agent, success=True, summary="test ok")

    tasks = [
        SubTask("t1", "build", "build", "codex", [], max_retries=3),
        SubTask("t2", "test", "test", "claude", ["t1"]),
    ]

    result = execute_plan(tasks, runner)

    assert result.success is True
    assert tasks[0].status == TaskStatus.COMPLETED
    assert tasks[1].status == TaskStatus.COMPLETED
    assert codex_calls == 2


# ---------- 事件回调 ----------

def test_event_callbacks_with_retry_and_fallback():
    """验证 retrying / fallback 事件回调。"""
    events: list[tuple[str, str]] = []  # (event_type, task_name)

    def on_event(event_type: str, task: SubTask):
        events.append((event_type, task.name))

    def runner(agent: str, task: str, context: str | None):
        if agent == "codex":
            return AgentRunResult(agent=agent, success=False, summary="", error="fail")
        return AgentRunResult(agent=agent, success=True, summary="ok")

    tasks = [
        SubTask("t1", "build", "build", "codex", [], max_retries=2, fallback_agent="claude"),
    ]

    result = execute_plan(tasks, runner, on_event=on_event)

    assert result.success is True
    event_types = [e[0] for e in events]
    assert "started" in event_types
    assert "retrying" in event_types
    assert "fallback" in event_types
    assert "completed" in event_types


# ---------- SubTask 字段 ----------

def test_subtask_default_fields():
    t = SubTask("t1", "test", "do test", "codex", [])
    assert t.max_retries == 1
    assert t.fallback_agent == ""
    assert t.retry_count == 0
    assert t.tried_agents == []


def test_subtask_custom_fields():
    t = SubTask("t1", "test", "do test", "codex", [], max_retries=3, fallback_agent="claude")
    assert t.max_retries == 3
    assert t.fallback_agent == "claude"


# ---------- 异常处理 ----------

def test_runner_exception_triggers_retry():
    """runner 抛异常时也触发重试。"""
    call_count = 0

    def runner(agent: str, task: str, context: str | None):
        nonlocal call_count
        call_count += 1
        if call_count < 2:
            raise RuntimeError("crash")
        return AgentRunResult(agent=agent, success=True, summary="ok")

    tasks = [
        SubTask("t1", "build", "build", "codex", [], max_retries=3),
    ]

    result = execute_plan(tasks, runner)

    assert result.success is True
    assert tasks[0].status == TaskStatus.COMPLETED
    assert call_count == 2


def test_runner_exception_with_fallback():
    """runner 抛异常, 重试耗尽后换 fallback。"""
    call_log: list[str] = []

    def runner(agent: str, task: str, context: str | None):
        call_log.append(agent)
        if agent == "codex":
            raise RuntimeError("codex crash")
        return AgentRunResult(agent=agent, success=True, summary="claude ok")

    tasks = [
        SubTask("t1", "build", "build", "codex", [], max_retries=2, fallback_agent="claude"),
    ]

    result = execute_plan(tasks, runner)

    assert result.success is True
    assert tasks[0].status == TaskStatus.COMPLETED
    assert tasks[0].agent == "claude"
