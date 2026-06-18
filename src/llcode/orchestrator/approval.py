"""权限审批系统 — 控制子 Agent 能不能执行。

三种模式:
- auto (默认): 读操作放行, 写操作弹审批
- on_write: 任何修改操作弹审批
- always: 每一步都弹审批

参考: Crush/OpenCode 的 allow once / allow for session / deny 模式。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Literal

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt

logger = logging.getLogger(__name__)
console = Console()

ApprovalMode = Literal["auto", "on_write", "always"]

# 写操作关键词 (用于 auto 模式判断)
_WRITE_KEYWORDS = [
    "write", "create", "edit", "modify", "update", "delete", "remove",
    "add", "change", "generate", "implement", "build", "deploy",
    "save", "commit", "push", "upload", "install", "配置", "创建",
    "修改", "删除", "添加", "实现", "生成", "部署", "写入",
]

# 代码 Agent (写操作风险高)
_CODE_AGENTS = {"codex", "opencode"}


@dataclass
class ApprovalDecision:
    """一次审批决定。"""
    action: str  # "allow_once" | "allow_session" | "deny"
    reason: str = ""


class ApprovalPolicy:
    """审批策略引擎。

    session 级别: "allow_session" 的决定在整个会话中生效,
    同一 agent + 任务类型不再弹审批。
    """

    # Class-level hook to redirect approvals (e.g. to the API approval queue)
    web_callback = None

    def __init__(self, mode: ApprovalMode = "auto"):
        self.mode = mode
        # session 级别已批准的 (agent, task_prefix) 集合
        self._session_approvals: set[tuple[str, str]] = set()

    def needs_approval(self, agent: str, task_desc: str) -> bool:
        """判断此次任务是否需要审批。"""
        if self.mode == "always":
            return True
        if self.mode == "on_write":
            return self._is_write_task(task_desc)
        # auto 模式: 写操作 + 代码 Agent
        if self.mode == "auto":
            if agent in _CODE_AGENTS and self._is_write_task(task_desc):
                return True
            return False
        return False

    def prompt_approval(self, agent: str, task_desc: str) -> ApprovalDecision:
        """弹出审批界面, 返回用户选择。"""
        # 检查 session 级别是否已批准
        key = self._session_key(agent, task_desc)
        if key in self._session_approvals:
            return ApprovalDecision(action="allow_session", reason="已在本会话中批准")

        # If a web callback is set, redirect there
        if self.web_callback is not None:
            try:
                res = self.web_callback(agent, task_desc)
                if res.action == "allow_session":
                    self._session_approvals.add(key)
                return res
            except Exception as e:
                logger.error(f"Web approval callback failed: {e}. Falling back to CLI.")

        console.print()
        console.print(Panel(
            f"[yellow]⚠ 需要审批[/yellow]\n"
            f"Agent: [bold]{agent}[/bold]\n"
            f"任务: {task_desc[:200]}",
            title="权限审批",
            border_style="yellow",
        ))
        console.print("  [green]a[/green] — 允许此次 (allow once)")
        console.print("  [green]s[/green] — 允许本次会话 (allow session)")
        console.print("  [red]d[/red] — 拒绝 (deny)")

        try:
            inp = Prompt.ask("[bold]选择[/bold]", default="a").strip().lower()
        except (EOFError, KeyboardInterrupt):
            inp = "a"

        if inp == "s":
            self._session_approvals.add(key)
            return ApprovalDecision(action="allow_session", reason="已批准本次会话")
        if inp == "d":
            return ApprovalDecision(action="deny", reason="用户拒绝")
        return ApprovalDecision(action="allow_once", reason="已批准此次")

    def reset_session(self) -> None:
        """清空会话级别批准 (新对话时调用)。"""
        self._session_approvals.clear()

    def _is_write_task(self, task_desc: str) -> bool:
        """判断任务描述是否涉及写操作。"""
        desc_lower = task_desc.lower()
        for kw in _WRITE_KEYWORDS:
            if kw in desc_lower:
                return True
        return False

    def _session_key(self, agent: str, task_desc: str) -> tuple[str, str]:
        """生成 session 级别 key: (agent, 任务类型前缀)。"""
        # 取任务描述的前 60 字符作为类型标识
        prefix = task_desc[:60].lower().strip()
        return (agent, prefix)
