"""LLCode 安装/初始化辅助命令：init --wizard / doctor / upgrade。

放在独立文件里，避免 cli.py 改动过大；cli.py 里通过
from .install_cmds import run_init_wizard, cmd_doctor, cmd_upgrade
来挂命令。
"""
from __future__ import annotations

import argparse
import subprocess as sp
import sys
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt

console = Console()


def run_init_wizard(config_path: Path) -> int:
    """交互式 LLM provider 配置向导。"""
    import yaml
    from .config import LLMProvider, test_llm_connection

    console.print()
    console.print(Panel.fit(
        "[bold cyan]LLCode 初始化向导[/bold cyan]\n"
        "[dim]逐步填写 LLM provider、API key、主 provider。\n"
        "随时 Ctrl+C 退出。[/dim]",
        border_style="cyan",
    ))

    try:
        data: dict[str, Any] = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    except Exception as e:
        console.print(f"[red]读取配置失败:[/red] {e}")
        return 1

    providers = data.get("providers") or {}
    if not isinstance(providers, dict):
        providers = {}

    presets = {
        "1": ("openai",     "https://api.openai.com/v1",                "gpt-4o"),
        "2": ("deepseek",   "https://api.deepseek.com/v1",              "deepseek-chat"),
        "3": ("zhipu",      "https://open.bigmodel.cn/api/paas/v4",     "glm-4-plus"),
        "4": ("openrouter", "https://openrouter.ai/api/v1",             "anthropic/claude-3.5-sonnet"),
        "5": ("volces",     "https://ark.cn-beijing.volces.com/api/v3", "doubao-pro-32k"),
        "6": ("custom",     "",                                         ""),
    }

    console.print()
    console.print("[bold]Step 1/3 - LLM provider[/bold]")
    console.print("  [cyan]1[/cyan] OpenAI")
    console.print("  [cyan]2[/cyan] DeepSeek")
    console.print("  [cyan]3[/cyan] ZhipuAI")
    console.print("  [cyan]4[/cyan] OpenRouter")
    console.print("  [cyan]5[/cyan] Volces (Doubao)")
    console.print("  [cyan]6[/cyan] Custom (OpenAI compatible)")
    console.print("  [cyan]s[/cyan] Skip")
    choice = Prompt.ask("Pick", choices=["1", "2", "3", "4", "5", "6", "s"], default="2")

    if choice == "s":
        console.print("[yellow]Skipped.[/yellow]")
        return 0

    name, base_url, default_model = presets[choice]
    if choice == "6":
        name = Prompt.ask("provider name", default="custom")
        base_url = Prompt.ask("base_url")
        default_model = Prompt.ask("model", default="")

    console.print()
    console.print(f"[bold]Step 2/3 - api_key for {name}[/bold]")
    console.print("[dim]Stored in local config/local.yaml only, never committed.[/dim]")
    api_key = Prompt.ask(f"{name} api_key")
    if default_model:
        model = Prompt.ask("model (Enter for default)", default=default_model)
    else:
        model = Prompt.ask("model")

    providers[name] = {
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "max_tokens": 128000,
    }
    data["providers"] = providers

    orchestrator = data.get("orchestrator") or {}
    if not isinstance(orchestrator, dict):
        orchestrator = {}
    orchestrator["main_provider"] = name
    data["orchestrator"] = orchestrator

    try:
        config_path.write_text(
            yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        console.print(f"[green]OK[/green] wrote {config_path}")
    except Exception as e:
        console.print(f"[red]write failed:[/red] {e}")
        return 1

    console.print()
    console.print(f"[bold]Step 3/3 - test connectivity[/bold]")
    try:
        provider = LLMProvider(name=name, base_url=base_url, api_key=api_key, model=model)
        result = test_llm_connection(provider)
        if isinstance(result, dict) and result.get("ok"):
            console.print(f"[green]OK[/green] connected, latency {result.get('latency_ms', '?')} ms")
        else:
            err = (result or {}).get("error", "unknown") if isinstance(result, dict) else str(result)
            console.print(f"[yellow]warn:[/yellow] {err}")
            console.print(f"[dim]Run [bold]llcode models test {name}[/bold] later to retry.[/dim]")
    except Exception as e:
        console.print(f"[yellow]warn:[/yellow] {e}")

    console.print()
    console.print("[green]Init complete.[/green] Next:")
    console.print("  [cyan]llcode check[/cyan]")
    console.print("  [cyan]llcode chat[/cyan]")
    console.print("  [cyan]llcode ui[/cyan]")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    """一键体检。"""
    from .agents import detect_all
    from .config import CONFIG_DIR, PROJECT_ROOT, is_real_llm_api_key, load_config

    console.print()
    console.print(Panel.fit("[bold cyan]LLCode Doctor[/bold cyan]", border_style="cyan"))

    issues: list[str] = []
    warnings: list[str] = []

    def ok(msg: str) -> None:
        console.print(f"  [green]OK[/green] {msg}")

    def warn(msg: str) -> None:
        console.print(f"  [yellow]warn[/yellow] {msg}")
        warnings.append(msg)

    def fail(msg: str) -> None:
        console.print(f"  [red]FAIL[/red] {msg}")
        issues.append(msg)

    console.print("[bold]Python[/bold]")
    py_major, py_minor = sys.version_info[:2]
    if (py_major, py_minor) >= (3, 11):
        ok(f"Python {py_major}.{py_minor} (>= 3.11)")
    else:
        fail(f"Python {py_major}.{py_minor} too old, need >= 3.11")

    console.print("[bold]Deps[/bold]")
    for mod in ("flask", "requests", "yaml", "rich"):
        try:
            __import__(mod)
            ok(f"{mod}")
        except ImportError:
            fail(f"{mod} missing. run: pip install -e .[all]")

    console.print("[bold]Config[/bold]")
    config_file = CONFIG_DIR / "local.yaml"
    if config_file.exists():
        ok(str(config_file))
    else:
        warn(f"{config_file} not found. run: llcode init --wizard")

    console.print("[bold]Provider[/bold]")
    try:
        cfg = load_config(None)
        real_providers = [p for p in cfg.providers.values() if is_real_llm_api_key(p.api_key)]
        if real_providers:
            for p in real_providers:
                ok(f"{p.name} ({p.model}) {p.base_url}")
        elif is_real_llm_api_key(cfg.llm.api_key):
            ok(f"legacy llm.api_key set ({cfg.llm.model})")
        else:
            warn("no provider has a real api_key")
    except Exception as e:
        fail(f"load config: {e}")

    console.print("[bold]Sub-agents[/bold]")
    try:
        detected = detect_all()
        any_ready = False
        for name, info in detected.items():
            installed = getattr(info, "installed", False) or getattr(info, "available", False)
            if installed:
                ok(f"{name}: {getattr(info, 'version', None) or 'installed'}")
                any_ready = True
            else:
                console.print(f"  [dim].[/dim] {name}: not installed")
        if not any_ready:
            warn("no sub-agent installed; main agent falls back to builtin tools only")
    except Exception as e:
        warn(f"agent detection error: {e}")

    console.print("[bold]Data dir[/bold]")
    data_dir = PROJECT_ROOT / "data"
    if data_dir.exists():
        ok(str(data_dir))
    else:
        warn(f"{data_dir} not found (auto-created on first run)")

    console.print()
    if issues:
        console.print(f"[red]{len(issues)} issue(s) need fixing[/red]")
        return 1
    if warnings:
        console.print(f"[yellow]{len(warnings)} warning(s) (non-blocking)[/yellow]")
    else:
        console.print("[green]All good.[/green]")
    return 0


def cmd_upgrade(args: argparse.Namespace) -> int:
    """git pull + pip reinstall (only for installs at ~/.llcode/ from install.sh/install.ps1)."""
    home = Path.home() / ".llcode"
    repo_dir = home / "repo"
    venv_dir = home / "venv"

    if not repo_dir.exists():
        console.print("[yellow]~/.llcode/repo not found.[/yellow]")
        console.print("[dim]llcode upgrade only works for installs done by install.sh / install.ps1.[/dim]")
        console.print("[dim]If you installed via git clone + pip install -e ., upgrade manually:[/dim]")
        console.print("  [cyan]git pull && pip install -e .[all][/cyan]")
        return 1

    venv_py = venv_dir / "Scripts" / "python.exe"
    if not venv_py.exists():
        venv_py = venv_dir / "bin" / "python"
    if not venv_py.exists():
        console.print(f"[red]venv python not found: {venv_dir}[/red]")
        return 1

    console.print(f"[cyan]==>[/cyan] git pull  ({repo_dir})")
    rc = sp.call(["git", "-C", str(repo_dir), "pull", "--ff-only"])
    if rc != 0:
        console.print("[red]git pull failed[/red]")
        return rc

    console.print(f"[cyan]==>[/cyan] pip install -e .[all]")
    rc = sp.call([str(venv_py), "-m", "pip", "install", "-e", f"{repo_dir}[all]", "--quiet"])
    if rc != 0:
        console.print("[red]pip install failed[/red]")
        return rc

    console.print("[green]OK[/green] upgrade complete.")
    return 0
