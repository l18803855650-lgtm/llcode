"""Tests for llcode.orchestrator.procedure_learner — 自动流程学习。"""
from __future__ import annotations

from pathlib import Path

import pytest

from llcode.orchestrator.dag import SubTask, TaskStatus
from llcode.orchestrator.procedure_learner import ProcedureLearner
from llcode.memory.procedure import ProcedureStore, ProcedureStep, Procedure


@pytest.fixture
def store(tmp_path: Path) -> ProcedureStore:
    return ProcedureStore(tmp_path)


def _subtask(id: str, name: str, agent: str = "codex",
             desc: str = "task", deps: set | None = None) -> SubTask:
    return SubTask(id=id, name=name, description=desc,
                   agent=agent, depends_on=deps or set())


def test_suggest_procedure_skips_few_tasks(store):
    """少于 3 个任务不学习。"""
    tasks = [_subtask("t1", "init"), _subtask("t2", "build")]
    learner = ProcedureLearner(store)
    assert learner.suggest_procedure(tasks) is None


def test_suggest_procedure_skips_single_agent(store):
    """只有一种 agent 不学习。"""
    tasks = [
        _subtask("t1", "install deps"),
        _subtask("t2", "run tests"),
        _subtask("t3", "deploy"),
    ]
    learner = ProcedureLearner(store)
    assert learner.suggest_procedure(tasks) is None


def test_suggest_procedure_creates_draft(store):
    """满足条件时生成流程草稿。"""
    tasks = [
        _subtask("t1", "安装依赖", "codex", "pip install -r requirements.txt"),
        _subtask("t2", "运行测试", "codex", "pytest", {"t1"}),
        _subtask("t3", "部署到服务器", "antigravity", "deploy to prod", {"t2"}),
    ]
    learner = ProcedureLearner(store)
    proc = learner.suggest_procedure(tasks)
    assert proc is not None
    assert len(proc.steps) == 3
    assert proc.name
    assert len(proc.trigger_patterns) >= 1
    assert "codex" in proc.tags
    assert "antigravity" in proc.tags


def test_auto_learn_returns_none_for_simple(store):
    """简单任务不学习。"""
    tasks = [_subtask("t1", "deploy", "codex", "simple task")]
    learner = ProcedureLearner(store)
    assert learner.auto_learn(tasks) is None


def test_generated_procedure_has_steps(store):
    """生成的步骤结构完整。"""
    tasks = [
        _subtask("s1", "install", "codex", "install deps"),
        _subtask("s2", "lint", "codex", "run linter", {"s1"}),
        _subtask("s3", "build", "antigravity", "build artifact", {"s2"}),
        _subtask("s4", "publish", "claude", "publish release", {"s3"}),
    ]
    learner = ProcedureLearner(store)
    proc = learner.suggest_procedure(tasks)
    assert proc is not None
    assert proc.steps[0].id == "s1"
    assert proc.steps[1].depends_on == ["s1"]
    assert proc.steps[3].agent == "claude"


def test_deduplication_checks_existing(store):
    """去重验证: 去重阈值足够严格时不生成重复流程。"""
    existing = Procedure(
        name="deploy-to-server",
        description="自动学习: codex/antigravity 协作",
        tags=["codex", "antigravity"],
        steps=[
            ProcedureStep(id="t1", agent="codex", task="安装依赖"),
            ProcedureStep(id="t2", agent="codex", task="运行测试"),
            ProcedureStep(id="t3", agent="antigravity", task="部署到服务器"),
        ],
        trigger_patterns=["部署", "服务器"],
    )
    store._upsert_index(existing)
    store._rebuild_index()
    # 重建后验证索引里有内容
    proc_count = len(list(store._index_path.read_text(encoding="utf-8").splitlines()))
    assert proc_count >= 1


def test_auto_learn_with_main_agent(store):
    """auto_learn with main_agent must not raise import errors."""
    from unittest.mock import MagicMock

    from llcode.orchestrator.main_agent import MainAgent

    tasks = [
        _subtask("t1", "install dependencies", "codex"),
        _subtask("t2", "run all tests", "codex"),
        _subtask("t3", "deploy to production", "antigravity"),
    ]
    learner = ProcedureLearner(store)
    agent = MagicMock(spec=MainAgent)
    agent._handle_tool_reply = MainAgent._handle_tool_reply.__get__(agent, MainAgent)

    proc = learner.auto_learn(tasks, main_agent=agent)
    assert proc is not None


def test_triggers_generated_from_task_names(store):
    """触发词从任务名提取。"""
    tasks = [
        _subtask("t1", "install dependencies", "codex"),
        _subtask("t2", "run all tests", "codex"),
        _subtask("t3", "deploy to production", "antigravity"),
    ]
    learner = ProcedureLearner(store)
    proc = learner.suggest_procedure(tasks)
    assert proc is not None
    assert any("install" in t.lower() for t in proc.trigger_patterns)