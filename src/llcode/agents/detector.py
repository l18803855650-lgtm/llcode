"""本机 agent 自动检测 — 对应 PLAN §6。

启动时扫描 PATH / 已知安装路径, 探测版本与能力, 结果驱动后续分工
(未检测到的 agent 不会被派活)。
"""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

from rich.console import Console

console = Console()

# 已知的额外安装路径兜底 (Windows)
KNOWN_PATHS: dict[str, list[str]] = {
    "antigravity": [
        r"C:\Users\{user}\AppData\Local\Programs\Antigravity IDE\resources\app\bin\agy.cmd",
        r"C:\Users\{user}\AppData\Local\Programs\Antigravity IDE\agy.cmd",
    ],
}


@dataclass
class AgentInfo:
    name: str
    found: bool = False
    path: str = ""
    version: str = ""
    # 能力探测结果
    non_interactive_ok: bool = False  # 能否非交互调用
    status: str = "missing"  # ready | warning | missing
    note: str = ""
    capabilities: list[str] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _which(name: str) -> str:
    """PATH 查找 + cmd 后缀兜底。"""
    p = shutil.which(name)
    if p:
        return p
    for ext in (".cmd", ".exe", ".bat"):
        p = shutil.which(name + ext)
        if p:
            return p
    return ""


def _try_version(cmd: list[str], timeout: float = 8.0) -> str:
    # Windows 上 npm 全局命令是 .CMD shim, 不能直接 spawn (WinError 2), 必须 shell=True。
    # 统一用 shell=True 跑版本探测, 兼容 exe/cmd/shim。
    try:
        r = subprocess.run(
            " ".join(cmd), capture_output=True, text=True, timeout=timeout,
            shell=True, errors="replace",
        )
        out = (r.stdout + r.stderr).strip()
        for line in out.splitlines():
            line = line.strip()
            if line:
                return line[:80]
        return out[:80] if out else ""
    except Exception as e:
        return f"(err: {e})"


def _has_process(process_name: str) -> bool:
    """Windows 进程检测, 用于识别无 CLI 的桌面 agent。"""
    try:
        r = subprocess.run(
            f'tasklist /FI "IMAGENAME eq {process_name}"',
            capture_output=True,
            text=True,
            shell=True,
            timeout=5,
            errors="replace",
        )
        return process_name.lower() in (r.stdout + r.stderr).lower()
    except Exception:
        return False


def detect_all() -> dict[str, AgentInfo]:
    """扫描所有已知 agent。返回 {name: AgentInfo}。"""
    import os

    user = os.environ.get("USERNAME") or os.environ.get("USER") or "llx"
    result: dict[str, AgentInfo] = {}

    targets = {
        "codex": (["codex", "--version"], ["codex"]),
        "claude": (["claude", "--version"], ["claude"]),
        "zcode": (["zcode", "--version"], ["zcode"]),
        "antigravity": (["agy", "--version"], ["agy", "antigravity"]),
        "opencode": (["opencode", "--version"], ["opencode"]),
    }

    for name, (ver_cmd, names) in targets.items():
        info = AgentInfo(name=name)
        # 1. PATH 查找
        for nm in names:
            p = _which(nm)
            if p:
                info.path = p
                info.found = True
                break
        # 2. 已知路径兜底
        if not info.found and name in KNOWN_PATHS:
            for tmpl in KNOWN_PATHS[name]:
                cand = Path(tmpl.replace("{user}", user))
                if cand.exists():
                    info.path = str(cand)
                    info.found = True
                    break
        if info.found:
            info.version = _try_version(ver_cmd)
            info.non_interactive_ok = True  # 基本乐观, 调用时再验证
            info.status = "ready"
            if name == "antigravity":
                info.note = "agy v2 headless 输出捕获可能不稳, 调用时降级处理"
                info.status = "warning"
            elif name == "opencode":
                info.note = "第三方 coding agent; 命令模板可在 config/local.yaml 覆盖"
            elif name == "zcode":
                info.non_interactive_ok = False
                info.status = "warning"
                info.note = (
                    "ZCode 即使存在命令入口, 当前仍按 desktop-only 处理; "
                    "默认不进入派活候选, 直到确认稳定非交互 CLI。"
                )
        else:
            info.status = "missing"
            info.note = "未检测到, 不会被派活"
        info.capabilities = _capabilities_for(name)
        result[name] = info

    # 3. zcode 特殊处理: 它是桌面应用(Electron), 默认没有 PATH 上的 CLI 入口。
    #    检测 ZCode.exe 进程 / 安装目录, 如实标记为"桌面应用, 暂不可被 spawn 调用"。
    zc = result.get("zcode")
    if zc and not zc.found:
        zcode_home = Path(f"C:\\Users\\{user}\\.zcode")
        desktop_installed = _has_process("ZCode.exe") or zcode_home.exists()
        if desktop_installed:
            zc.found = True
            zc.path = str(zcode_home) if zcode_home.exists() else "(ZCode.exe running)"
            zc.version = "(桌面应用)"
            zc.non_interactive_ok = False
            zc.status = "warning"
            zc.capabilities = _capabilities_for("zcode")
            zc.note = (
                "ZCode 是桌面应用, 无标准 CLI 入口(不像 codex/claude)。"
                "暂不可被 spawn 调用; 其能力(MCP/skill)在 IDE 内部使用。"
                "后续可探索通过其内部 HTTP/IPC 接口接入。"
            )
        else:
            zc.note = "未检测到 ZCode 桌面应用"

    return result


def apply_custom_agents(detected: dict[str, AgentInfo], agents_cfg: dict) -> dict[str, AgentInfo]:
    """把 config 里自定义的子 agent (有 command) 合并进检测结果。

    - 已检测到的 agent: 若 config 提供了 command, 视为显式可用 (status 提升为 ready)。
    - 未检测到但 config 给了 command 的: 作为自定义 agent 加入 (found=True, ready)。
    这样开源用户可以在 config/local.yaml 或 UI 里手动登记本机任意 CLI agent。
    """
    for name, ac in (agents_cfg or {}).items():
        command = ac.command if hasattr(ac, "command") else (ac.get("command", "") if isinstance(ac, dict) else "")
        if not command:
            continue
        info = detected.get(name)
        if info is None:
            info = AgentInfo(name=name)
            detected[name] = info
        if not info.found:
            info.found = True
            info.path = "(custom command)"
            info.version = "(custom)"
            info.note = "自定义 agent (来自配置)"
        info.non_interactive_ok = True
        if info.status not in ("ready", "warning"):
            info.status = "ready"
        if not info.capabilities:
            info.capabilities = _capabilities_for(name) or ["custom"]
    return detected


def _capabilities_for(name: str) -> list[str]:
    return {
        "codex": ["code", "edit", "test", "json-events"],
        "claude": ["plan", "review", "docs", "json-output"],
        "zcode": ["desktop", "mcp-in-ide"],
        "antigravity": ["frontend", "visual", "prototype"],
        "opencode": ["code", "plan", "third-party"],
    }.get(name, [])


def print_detection_table(infos: dict[str, AgentInfo]) -> None:
    from rich.table import Table

    table = Table(title="本机 Agent 检测结果", show_header=True, header_style="bold cyan")
    table.add_column("Agent", style="white")
    table.add_column("状态", style="white")
    table.add_column("版本", style="dim")
    table.add_column("路径", style="dim", overflow="fold")
    table.add_column("备注", style="yellow")

    status_style = {
        "ready": "[green][OK] ready[/green]",
        "warning": "[yellow][WARN] warning[/yellow]",
        "missing": "[red][MISS] missing[/red]",
    }
    for name, info in infos.items():
        table.add_row(
            name,
            status_style.get(info.status, info.status),
            info.version[:40],
            info.path[:50] or "-",
            info.note,
        )
    console.print(table)


def save_detection(infos: dict[str, AgentInfo], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {name: info.to_dict() for name, info in infos.items()}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
