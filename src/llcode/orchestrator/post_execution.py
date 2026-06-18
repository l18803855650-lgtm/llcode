"""Hooks that run after DAG execution completes."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from .procedure_learner import ProcedureLearner

if TYPE_CHECKING:
    from ..memory.procedure import Procedure
    from .dag import ExecutionResult
    from .main_agent import MainAgent

logger = logging.getLogger(__name__)


def format_procedure_suggestion(proc: Procedure) -> str:
    """Human-readable suffix appended after a successful multi-agent DAG."""
    steps = ", ".join(f"{s.id}({s.agent})" for s in proc.steps)
    return (
        f"\n\n---\n"
        f"检测到可复用的编排模式 ({len(proc.steps)} 步, {len(proc.tags)} 种 agent)。\n"
        f"流程名: {proc.name}\n"
        f"描述: {proc.description}\n"
        f"步骤: {steps}\n"
        f"如需保存为可复用流程，请回复「保存流程 {proc.name}」或运行 "
        f"`llcode memory procedure add`。"
    )


def learn_from_dag(agent: MainAgent, dag_result: ExecutionResult) -> str:
    """Suggest a reusable procedure after a successful DAG run."""
    if not dag_result.success:
        return ""

    store = agent._get_procedure_store()  # noqa: SLF001
    learner = ProcedureLearner(store, main_agent=agent)
    proc = learner.suggest_procedure(dag_result.tasks)
    if proc is None:
        return ""

    logger.info("Post-DAG procedure suggestion: %s", proc.name)
    return format_procedure_suggestion(proc)
