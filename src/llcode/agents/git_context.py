"""Git 上下文 — 检测当前目录的 git 状态并注入子 agent。

用法:
  ctx = GitContext(cwd="/path/to/project")
  ctx.summary  -> "[Git: 分支 feat/xxx, 3 个文件未暂存]"
  ctx.diff_stat -> "src/main.py | 10 ++++-----"
"""
from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class GitContext:
    """提供当前 git 仓库的快照上下文。"""

    def __init__(self, cwd: str | Path | None = None):
        self.cwd = Path(cwd) if cwd else Path.cwd()
        self._data: dict[str, Any] = {}
        self._refresh()

    def _refresh(self) -> None:
        """执行 git 命令并解析结果。"""
        self._data = {
            "is_git": False,
            "branch": "",
            "diff_stat": "",
            "status_short": "",
            "changed_files": 0,
            "ahead": 0,
            "behind": 0,
            "error": "",
        }
        # 快速检测是否是 git 仓库
        if not self._git_cmd("rev-parse --is-inside-work-tree"):
            return
        self._data["is_git"] = True
        self._data["branch"] = self._git_cmd("rev-parse --abbrev-ref HEAD") or "(detached)"

        # 文件变更统计
        diff = self._git_cmd("diff --stat")
        self._data["diff_stat"] = diff or ""
        status = self._git_cmd("status --short")
        self._data["status_short"] = status or ""

        # 计算变更文件数
        if status:
            self._data["changed_files"] = len([l for l in status.splitlines() if l.strip()])

        # 与上游比较
        ahead_behind = self._git_cmd("rev-list --count --left-right HEAD...@{upstream}")
        if ahead_behind:
            parts = ahead_behind.split()
            self._data["ahead"] = int(parts[0]) if len(parts) > 0 else 0
            self._data["behind"] = int(parts[1]) if len(parts) > 1 else 0

    def _git_cmd(self, args: str, timeout: int = 5) -> str:
        """执行 git 命令并返回 stdout。"""
        try:
            r = subprocess.run(
                f"git {args}",
                shell=True,
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=str(self.cwd),
            )
            if r.returncode == 0:
                return r.stdout.strip()
            return ""
        except (subprocess.TimeoutExpired, OSError) as e:
            self._data["error"] = str(e)
            return ""

    @property
    def summary(self) -> str:
        """返回一句话 Git 上下文摘要。"""
        if not self._data.get("is_git"):
            return ""
        parts = [f"分支: {self._data['branch']}"]
        files = self._data.get("changed_files", 0)
        if files > 0:
            parts.append(f"{files} 个文件未暂存")
        ahead = self._data.get("ahead", 0)
        behind = self._data.get("behind", 0)
        if ahead > 0:
            parts.append(f"领先上游 {ahead} 提交")
        if behind > 0:
            parts.append(f"落后上游 {behind} 提交")
        return ", ".join(parts)

    @property
    def for_prompt(self) -> str:
        """返回可直接拼接到 agent task 描述的 Git 上下文。"""
        if not self._data.get("is_git"):
            return ""
        lines = [f"[Git: {self.summary}]"]
        diff = self._data.get("diff_stat", "")
        if diff:
            lines.append(f"变更概览:\n{diff}")
        status = self._data.get("status_short", "")
        if status:
            lines.append(f"未暂存文件:\n{status[:1000]}")
        return "\n".join(lines)

    @property
    def is_git(self) -> bool:
        return bool(self._data.get("is_git"))