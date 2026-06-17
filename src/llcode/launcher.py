"""LLCode 桌面启动器 — 双击运行 Web 控制台。

打包后:
  llcode.exe          → 双击打开 Web UI (本文件)
  llcode.exe chat ... → CLI 模式 (走 cli.main)

开发模式:
  python -m llcode.launcher → 双击模拟
  llcode chat ...           → CLI 模式
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def _project_root() -> Path:
    """项目根目录 (打包后与开发模式一致)。"""
    if getattr(sys, "frozen", False):
        # PyInstaller 打包后, exe 在 dist/llcode.exe
        return Path(sys.executable).resolve().parent
    # 开发模式: F:\llcode
    return Path(__file__).resolve().parents[2]


def _ensure_data_dirs(root: Path) -> None:
    """确保运行时数据目录存在。"""
    for d in ["data/memory", "data/runs", "data/feishu_media"]:
        (root / d).mkdir(parents=True, exist_ok=True)


def _open_browser(url: str) -> None:
    """在浏览器中打开 URL。"""
    import webbrowser
    webbrowser.open(url)


def main() -> int:
    """桌面入口: 无参数 → 交互式聊天; 有参数 → CLI。"""
    root = _project_root()
    os.chdir(root)
    _ensure_data_dirs(root)

    # 如果有 CLI 参数, 走 cli.main
    if len(sys.argv) > 1:
        from llcode.cli import main as cli_main
        return cli_main()

    # 无参数: 启动交互式聊天
    from llcode.config import load_config
    from llcode.tui import interactive_chat

    cfg = load_config()
    print()
    print("  LLCode v0.5 — 个人 Agent 调度中心")
    print("  输入 /help 查看命令")
    print()

    return interactive_chat(cfg)


if __name__ == "__main__":
    sys.exit(main())