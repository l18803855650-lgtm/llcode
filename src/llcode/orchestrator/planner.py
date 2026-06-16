"""LLM 智能任务拆解 — 两阶段规划 (Draft → Refine)。

主 LLM 输出初版计划后，自动做一次优化 pass：
1. 任务粒度检查：太粗拆细，太细合并
2. Agent 匹配度：根据 best_for/avoid_for 纠正不合理分配
3. 依赖完整性：补缺失的 depends_on，去错误依赖
4. 描述清晰度：给 needs_explicit_prompt 的 agent 补足上下文
5. 自动设置 fallback_agent：当有多个同类 agent 可用时
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

from openai import OpenAI

from ..agents import AgentProfile

logger = logging.getLogger(__name__)


# ── Refine 专用 System Prompt ─────────────────────────────────────

REFINE_SYSTEM_PROMPT = """你是一个任务计划优化器。你的职责是审查初版任务计划并输出优化后的版本。

## 输入
1. 用户原始请求
2. 初版任务计划 (JSON)
3. 可用 Agent 画像
4. 记忆上下文

## 你的任务
审查初版计划，检查以下维度，必要时修正：

### 1. 任务粒度
- 太粗（如"实现后端"）→ 拆成具体步骤
- 太细（如"修改一行代码"）→ 合并到相关任务

### 2. Agent 匹配度
根据画像检查每个任务的 agent 是否合适：
- 如果任务类型在 agent 的 avoid_for 列表里 → 必须换 agent
- 如果任务类型不在 agent 的 best_for 列表里，但有更合适的 agent → 建议换
- needs_explicit_prompt=true 的 agent（codex/opencode）→ 确保描述清晰自包含

### 3. 依赖完整性
- 补充缺失的 depends_on（如"测试"依赖"实现"）
- 移除错误的依赖（如依赖不存在的任务 id）
- 确保依赖关系是 DAG（无循环）

### 4. 描述清晰度
- 每个任务的 description 应该让目标 agent 能独立理解
- 如果描述模糊，补充具体要求和上下文

### 5. 自动设置 fallback_agent
- 当有多个同类 agent 可用时（如 codex 和 opencode），设置 fallback_agent

## 输出格式
返回 JSON：
```json
{
  "tasks": [...优化后的任务列表...],
  "changes": ["修改说明1", "修改说明2", ...]
}
```

## 重要规则
- 只改需要改的，不要过度修改
- 保持原 id 不变（除非新增任务）
- 新增任务 id 用 "t" + 数字，不与已有 id 冲突
- 如果原计划已经很好，返回原计划，changes 列表为空
"""


@dataclass
class PlanRefinement:
    """计划优化结果。"""
    original_tasks: list[dict[str, Any]]  # 初版
    refined_tasks: list[dict[str, Any]]   # 优化后
    changes: list[str] = field(default_factory=list)  # 修改说明
    was_refined: bool = False  # 是否有实质改动
    error: str = ""  # 如果优化失败，记录错误


def refine_plan(
    draft_tasks: list[dict[str, Any]],
    user_request: str,
    profiles: dict[str, AgentProfile],
    memory_context: str,
    client: OpenAI,
    model: str,
) -> PlanRefinement:
    """优化初版任务计划。

    Args:
        draft_tasks: 初版子任务列表 (raw dict from LLM)
        user_request: 原始用户请求
        profiles: 可用 agent 画像
        memory_context: 记忆召回文本
        client: OpenAI client
        model: 模型名

    Returns:
        PlanRefinement 包含优化后的任务和修改说明
    """
    if not draft_tasks:
        return PlanRefinement(
            original_tasks=[],
            refined_tasks=[],
            changes=["初版计划为空"],
            was_refined=False,
        )

    # 构造用户消息
    profiles_text = _render_profiles_for_refine(profiles)
    tasks_json = json.dumps(draft_tasks, ensure_ascii=False, indent=2)

    user_message = f"""## 用户原始请求
{user_request}

## 初版任务计划
```json
{tasks_json}
```

## 可用 Agent 画像
{profiles_text}

## 记忆上下文
{memory_context or '(暂无)'}

请审查并优化这个任务计划。返回 JSON 格式的结果。"""

    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": REFINE_SYSTEM_PROMPT},
                {"role": "user", "content": user_message},
            ],
            temperature=0.2,
            response_format={"type": "json_object"},
        )
    except Exception as e:
        logger.warning(f"Refine 调用 LLM 失败: {e}")
        return PlanRefinement(
            original_tasks=draft_tasks,
            refined_tasks=draft_tasks,
            changes=[],
            was_refined=False,
            error=str(e),
        )

    content = resp.choices[0].message.content or "{}"
    try:
        result = json.loads(content)
    except json.JSONDecodeError as e:
        logger.warning(f"Refine 结果解析失败: {e}")
        return PlanRefinement(
            original_tasks=draft_tasks,
            refined_tasks=draft_tasks,
            changes=[],
            was_refined=False,
            error=f"JSON 解析失败: {e}",
        )

    refined_tasks = result.get("tasks", draft_tasks)
    changes = result.get("changes", [])

    # 验证优化结果
    if not isinstance(refined_tasks, list):
        logger.warning("Refine 返回的 tasks 不是列表，使用原计划")
        return PlanRefinement(
            original_tasks=draft_tasks,
            refined_tasks=draft_tasks,
            changes=[],
            was_refined=False,
            error="tasks 不是列表",
        )

    # 检查是否有实质改动
    was_refined = bool(changes) or _tasks_differ(draft_tasks, refined_tasks)

    return PlanRefinement(
        original_tasks=draft_tasks,
        refined_tasks=refined_tasks,
        changes=changes,
        was_refined=was_refined,
    )


def _render_profiles_for_refine(profiles: dict[str, AgentProfile]) -> str:
    """渲染 agent 画像给 refine prompt 使用。"""
    lines = []
    for name, p in profiles.items():
        lines.append(
            f"### {name}\n"
            f"- 角色: {p.role}\n"
            f"- 擅长: {', '.join(p.best_for)}\n"
            f"- 不适合: {', '.join(p.avoid_for)}\n"
            f"- 需要清晰任务: {'是' if p.needs_explicit_prompt else '否'}"
        )
    return "\n\n".join(lines) if lines else "(暂无可用 agent)"


def _tasks_differ(original: list[dict], refined: list[dict]) -> bool:
    """比较两个任务列表是否有实质差异。"""
    if len(original) != len(refined):
        return True
    for o, r in zip(original, refined):
        # 比较 key 字段
        for key in ("id", "name", "description", "agent", "depends_on", "max_retries", "fallback_agent"):
            if o.get(key) != r.get(key):
                return True
    return False


# ── 简单规则检查（不调用 LLM）─────────────────────────────────────

def validate_plan_rules(
    tasks: list[dict[str, Any]],
    profiles: dict[str, AgentProfile],
) -> list[str]:
    """基于规则验证任务计划，返回问题列表（不修改）。

    用于快速发现问题，或在 LLM refine 失败时提供反馈。
    """
    issues = []
    task_ids = {t.get("id") for t in tasks}

    for t in tasks:
        tid = t.get("id", "?")
        agent = t.get("agent", "")
        desc = t.get("description", "")
        depends_on = t.get("depends_on", [])

        # 检查 agent 是否存在
        if agent not in profiles:
            issues.append(f"任务 {tid}: agent '{agent}' 不可用")

        # 检查 agent 匹配度
        profile = profiles.get(agent)
        if profile:
            # 检查是否在 avoid_for
            for avoid in profile.avoid_for:
                if avoid.lower() in desc.lower():
                    issues.append(f"任务 {tid}: agent '{agent}' 不适合 '{avoid}'，考虑换 agent")

            # 检查 needs_explicit_prompt
            if profile.needs_explicit_prompt and len(desc) < 20:
                issues.append(f"任务 {tid}: agent '{agent}' 需要更清晰的任务描述（至少 20 字）")

        # 检查依赖是否存在
        for dep in depends_on:
            if dep not in task_ids:
                issues.append(f"任务 {tid}: 依赖 '{dep}' 不存在")

        # 检查描述长度
        if len(desc) < 10:
            issues.append(f"任务 {tid}: 描述太短，补充具体内容")

    return issues


def suggest_fallback_agent(
    primary_agent: str,
    profiles: dict[str, AgentProfile],
) -> str:
    """根据 agent 画像建议 fallback_agent。

    规则：
    - codex ↔ opencode（都是代码实现）
    - claude ↔ zcode（都是规划/思考）
    - 其他返回空
    """
    code_agents = {"codex", "opencode"}
    think_agents = {"claude", "zcode"}

    if primary_agent in code_agents:
        others = code_agents - {primary_agent}
        for a in others:
            if a in profiles:
                return a

    if primary_agent in think_agents:
        others = think_agents - {primary_agent}
        for a in others:
            if a in profiles:
                return a

    return ""
