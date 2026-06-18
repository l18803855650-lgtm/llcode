"""从成功的多步 DAG 执行中自动学习可复用流程 (L4 程序记忆)。

触发: DAG 执行成功 + 子任务 >= 3 个 + agent 类型 >= 2 种
流程:
  1. 从 dag_result.tasks 提取步骤结构
  2. 分析依赖关系 → 自动填 depends_on
  3. 向量化后搜索已有流程去重
  4. 生成 Procedure 草稿
  5. 通过主 Agent 询问用户:"检测到重复模式，是否存为流程?"
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from ..memory.procedure import Procedure, ProcedureStep, ProcedureStore, MATCH_THRESHOLD

if TYPE_CHECKING:
    from .dag import SubTask
    from .main_agent import MainAgent, TurnResult

logger = logging.getLogger(__name__)

# 最小步骤数 (少于这个不学习)
MIN_STEPS = 3

# 需要多种 agent 才认为是"编排模式"
MIN_AGENT_TYPES = 2


class ProcedureLearner:
    """从 DAG 执行结果中学习可复用流程。"""

    def __init__(self, procedure_store: ProcedureStore, main_agent: MainAgent | None = None):
        self.store = procedure_store
        self.main_agent = main_agent

    def suggest_procedure(self, tasks: list[SubTask]) -> Procedure | None:
        """从任务列表自动生成 Procedure 草稿。

        Returns:
            Procedure 草稿 (未保存), 或 None (不满足学习条件)
        """
        if len(tasks) < MIN_STEPS:
            return None

        # 统计 agent 类型
        agent_types = {t.agent for t in tasks if t.agent}
        if len(agent_types) < MIN_AGENT_TYPES:
            return None

        # 提取步骤
        steps: list[ProcedureStep] = []
        for t in tasks:
            step = ProcedureStep(
                id=t.id,
                agent=t.agent or "codex",
                task=t.description or t.name,
                depends_on=list(t.depends_on),
                max_retries=t.max_retries,
                fallback_agent=t.fallback_agent or "",
            )
            steps.append(step)

        # 自动命名: 从第一个非 trivial 任务的 agent+描述截取
        name = self._generate_name(tasks, agent_types)

        # 生成触发词: 从任务名描述提取关键词
        trigger_patterns = self._generate_triggers(tasks)

        # 去重: 检查是否有高度相似的已有流程
        query_text = " ".join(f"{t.name} {t.description}" for t in tasks)
        existing = self.store.search(query_text)
        for proc, sim in existing:
            if sim >= MATCH_THRESHOLD + 0.15:  # 更严格去重
                logger.info(f"跳过学习: 已有相似流程 {proc.name} (相似度 {sim:.2f})")
                return None

        proc = Procedure(
            name=name,
            description=self._generate_description(tasks, agent_types),
            tags=list(agent_types),
            steps=steps,
            trigger_patterns=trigger_patterns,
            version=1,
            usage_count=0,
        )
        return proc

    def auto_learn(self, tasks: list[SubTask], main_agent=None) -> Procedure | None:
        """自动检测并询问用户是否保存流程。

        可以在 DAG 执行成功后直接调用。
        """
        proc = self.suggest_procedure(tasks)
        if proc is None:
            return None

        agent = main_agent or self.main_agent
        if agent is not None and hasattr(agent, "_handle_tool_reply"):
            from .main_agent import TurnResult
            from .post_execution import format_procedure_suggestion

            result = TurnResult()
            msg = format_procedure_suggestion(proc).lstrip("\n")
            agent._handle_tool_reply({"text": msg}, result)  # noqa: SLF001
            logger.info("建议保存流程: %s", proc.name)
        else:
            logger.info("检测到可复用流程: %s (未保存)", proc.name)

        return proc

    # ── 辅助方法 ──

    @staticmethod
    def _generate_name(tasks: list[SubTask], agent_types: set[str]) -> str:
        """从任务生成流程名称。"""
        # 取第一个非系统任务的描述关键词
        for t in tasks:
            if t.name and t.name.lower() not in ("init", "start", "done"):
                return t.name[:40]
        agents_str = "/".join(sorted(agent_types))
        return f"{agents_str} 多步流程"

    @staticmethod
    def _generate_description(tasks: list[SubTask], agent_types: set[str]) -> str:
        """生成流程描述。"""
        agents_str = "/".join(sorted(agent_types))
        steps_str = ", ".join(f"{t.id}({t.agent}: {t.name[:20]})" for t in tasks[:5])
        if len(tasks) > 5:
            steps_str += f" ... 共{len(tasks)}步"
        return f"自动学习: {agents_str} 协作, {steps_str}"

    @staticmethod
    def _generate_triggers(tasks: list[SubTask]) -> list[str]:
        """从任务名生成触发词。"""
        triggers = []
        for t in tasks:
            name = (t.name or "").lower().strip()
            # 取有意义的短语做触发词
            keywords = [w for w in name.split() if len(w) > 2]
            if keywords:
                triggers.append(" ".join(keywords[:3]))
        return triggers[:5]  # 最多 5 个触发词