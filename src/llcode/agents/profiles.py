"""子 agent 能力画像 — 对应 PLAN §4.1。

主 agent 依据这些结构化描述决定"谁干什么", 而不是靠名字猜。
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class AgentProfile:
    name: str
    role: str  # 一句话定位
    strength: list[str] = field(default_factory=list)
    best_for: list[str] = field(default_factory=list)
    avoid_for: list[str] = field(default_factory=list)
    needs_explicit_prompt: bool = False  # 必须给清晰任务


PROFILES: dict[str, AgentProfile] = {
    "codex": AgentProfile(
        name="codex",
        role="工程实现者 — 把明确需求变成可运行代码",
        strength=["代码生成", "重构", "补单测", "改 bug", "读改现有代码库"],
        best_for=["需求明确→产出代码", "改一个具体功能", "给函数补测试"],
        avoid_for=["架构选型讨论", "发散的产品决策", "纯聊天"],
        needs_explicit_prompt=True,
    ),
    "claude": AgentProfile(
        name="claude",
        role="思考者/通才 — 架构、推理、评审、长上下文分析",
        strength=["架构设计", "方案评审", "复杂推理", "写文档", "长上下文分析"],
        best_for=["开放式设计讨论", "方案选型", "代码 review", "写说明文档"],
        avoid_for=["没有上下文的琐碎实现"],
    ),
    "zcode": AgentProfile(
        name="zcode",
        role="规划者/本地通 — 任务拆解、本地环境操作",
        strength=["任务拆解", "本地环境操作", "规划", "用户熟悉的工具链"],
        best_for=["把大目标拆成步骤", "本地文件/环境操作"],
        avoid_for=["需要外部最新知识的事"],
    ),
    "antigravity": AgentProfile(
        name="antigravity",
        role="前端/创意 — UI/UX、可视化、需要'看'的产出",
        strength=["UI/UX", "可视化", "前端组件", "原型设计"],
        best_for=["做界面", "可视化图表", "前端原型"],
        avoid_for=["纯后端逻辑", "headless 输出不稳时降级"],
    ),
    "opencode": AgentProfile(
        name="opencode",
        role="第三方 coding agent — 用于验证可插拔 agent 适配层",
        strength=["代码生成", "规划", "第三方 CLI 集成"],
        best_for=["验证多 agent 适配", "明确的代码任务", "只读规划"],
        avoid_for=["命令模板未确认时的关键写入任务"],
        needs_explicit_prompt=True,
    ),
}


def _generic_profile(name: str) -> AgentProfile:
    """为没有内置画像的自定义 agent 生成一个通用画像。"""
    return AgentProfile(
        name=name,
        role=f"自定义子 agent ({name})",
        strength=["通用任务"],
        best_for=["明确的代码/文本任务"],
        avoid_for=[],
        needs_explicit_prompt=True,
    )


def available_profiles(detected: dict[str, "AgentInfo"]) -> dict[str, AgentProfile]:
    """只返回可被主 agent 非交互调用的 agent 画像。

    found=true 只代表本机安装了；non_interactive_ok=true 才代表可以被 runner 调用。
    例如 ZCode 桌面应用能检测到, 但没有标准 CLI, 因此暂不进入派活候选。
    自定义 agent (不在内置 PROFILES) 会获得一个通用画像。
    """
    out = {}
    for name, info in detected.items():
        if info.found and info.non_interactive_ok:
            out[name] = PROFILES.get(name) or _generic_profile(name)
    return out


# 为避免循环导入, 这里用 TYPE_CHECKING
from typing import TYPE_CHECKING  # noqa: E402

if TYPE_CHECKING:
    from .detector import AgentInfo
