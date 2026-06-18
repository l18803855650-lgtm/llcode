"""Built-in filesystem and shell tools for the main agent."""
from __future__ import annotations

import logging
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from .approval import ApprovalPolicy
from .runlog import log_agent_call
from ..services.safety import ToolSafetyPolicy

if TYPE_CHECKING:
    from ..config import Config
    from ..memory import MemoryStore

logger = logging.getLogger(__name__)


@dataclass
class BuiltinToolContext:
    """Dependencies required to execute built-in tools."""

    approval: ApprovalPolicy
    config: Config
    memory: MemoryStore
    plan_mode: bool
    cancel_event: object
    on_phase: Callable[[str], None] | None = None

    def phase(self, text: str) -> None:
        if self.on_phase:
            try:
                self.on_phase(text)
            except Exception:  # noqa: BLE001
                pass

    def resolve_path(self, path: str) -> Path:
        p = Path(path)
        if not p.is_absolute():
            p = Path.cwd() / p
        return p

    def safety(self) -> ToolSafetyPolicy:
        return ToolSafetyPolicy(self.config)


class BuiltinToolExecutor:
    """read_file / write_file / list_dir / run_command implementations."""

    def __init__(self, ctx: BuiltinToolContext) -> None:
        self._ctx = ctx

    def dispatch(self, tool: str, args: dict) -> str:
        if tool == "read_file":
            return self.read_file(args.get("path", ""))
        if tool == "list_dir":
            return self.list_dir(args.get("path", "") or ".")
        if tool == "write_file":
            return self.write_file(args.get("path", ""), args.get("content", ""))
        if tool == "run_command":
            return self.run_command(args.get("command", ""), args.get("reason", ""))
        return "未知内置工具"

    def read_file(self, path: str) -> str:
        if not path:
            return "错误: 缺少 path"
        self._ctx.phase(f"读取文件: {path}")
        try:
            p = self._ctx.resolve_path(path)
            ok, msg = self._ctx.safety().check_path(p)
            if not ok:
                return msg
            if not p.exists():
                return f"文件不存在: {p}"
            text = p.read_text(encoding="utf-8", errors="replace")
            if len(text) > 8000:
                text = text[:8000] + f"\n...[已截断, 共 {len(text)} 字符]"
            return f"[{p}]\n{text}"
        except Exception as e:  # noqa: BLE001
            return f"读取失败: {e}"

    def list_dir(self, path: str) -> str:
        self._ctx.phase(f"列目录: {path}")
        try:
            p = self._ctx.resolve_path(path)
            ok, msg = self._ctx.safety().check_path(p)
            if not ok:
                return msg
            if not p.exists():
                return f"目录不存在: {p}"
            entries = []
            for child in sorted(p.iterdir())[:200]:
                entries.append(("📁 " if child.is_dir() else "📄 ") + child.name)
            return f"[{p}] ({len(entries)} 项)\n" + "\n".join(entries)
        except Exception as e:  # noqa: BLE001
            return f"列目录失败: {e}"

    def write_file(self, path: str, content: str) -> str:
        if not path:
            return "错误: 缺少 path"
        if self._ctx.approval.needs_approval("write_file", "写入文件 " + path):
            decision = self._ctx.approval.prompt_approval("write_file", f"写入文件: {path}")
            if decision.action == "deny":
                return f"用户拒绝写入: {path}"
        self._ctx.phase(f"写入文件: {path}")
        try:
            p = self._ctx.resolve_path(path)
            ok, msg = self._ctx.safety().check_path(p)
            if not ok:
                return msg
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
            log_agent_call(
                self._ctx.config.runtime.runs_root,
                agent="self:write_file",
                task=f"write {path}",
                success=True,
                summary=f"{len(content)} 字符",
                project=self._ctx.memory.core.current_project,
            )
            return f"已写入 {p} ({len(content)} 字符)"
        except Exception as e:  # noqa: BLE001
            return f"写入失败: {e}"

    def run_command(self, command: str, reason: str = "") -> str:
        if not command:
            return "错误: 缺少 command"
        if getattr(self._ctx.cancel_event, "is_set", lambda: False)():
            return "已被用户打断"
        if self._ctx.plan_mode:
            return "Plan 模式下禁止执行命令 (仅规划)"
        ok, msg = self._ctx.safety().check_command(command)
        if not ok:
            return msg

        decision = self._ctx.approval.prompt_approval("self:command", command[:200])
        if decision.action == "deny":
            return f"用户拒绝执行命令: {decision.reason}"

        self._ctx.phase(f"执行命令: {command[:60]}")
        start = time.time()
        try:
            proc = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
                cwd=os.getcwd(),
            )
            out = (proc.stdout or "")[-4000:]
            err = (proc.stderr or "")[-1500:]
            ok = proc.returncode == 0
            log_agent_call(
                self._ctx.config.runtime.runs_root,
                agent="self:command",
                task=command,
                success=ok,
                elapsed=time.time() - start,
                summary=out[:400],
                error="" if ok else err[:400],
                output=proc.stdout or "",
                project=self._ctx.memory.core.current_project,
            )
            parts = [f"退出码 {proc.returncode}"]
            if out.strip():
                parts.append("stdout:\n" + out)
            if err.strip():
                parts.append("stderr:\n" + err)
            return "\n".join(parts)
        except subprocess.TimeoutExpired:
            return "命令超时 (180s) 已终止"
        except Exception as e:  # noqa: BLE001
            return f"命令执行失败: {e}"
