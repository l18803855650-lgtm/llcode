"""LLCode 终端交互界面 (TUI) — 类似 Codex CLI / Claude CLI 的聊天体验。

用法:
    llcode chat              → 进入交互模式
    llcode chat "消息"       → 单次消息后退出
"""
from __future__ import annotations

import logging
from typing import Any

from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table
from rich.text import Text
from rich import box

from . import __version__
from .config import Config
from .memory import MemoryStore
from .orchestrator import MainAgent, TurnResult
from .agents import detect_all, print_detection_table

console = Console()
logger = logging.getLogger(__name__)


def _render_result(result: TurnResult) -> str:
    """渲染一轮对话结果为富文本 (留给需要纯文本的地方)。"""
    return result.reply_text


def _show_tool_call(tool_name: str, args: dict, result: Any = None) -> None:
    """在终端显示工具调用信息。"""
    if tool_name == "dispatch":
        console.print(Panel(
            f"[yellow]派活:[/yellow] [bold]{args.get('agent', '?')}[/bold]\n"
            f"{args.get('task', '')[:300]}",
            title="[dim]Dispatch[/dim]",
            border_style="yellow",
            box=box.SQUARE,
        ))
    elif tool_name == "plan_tasks":
        tasks = args.get("tasks", [])
        reasoning = args.get("reasoning", "")
        console.print(Panel(
            f"[cyan]理由:[/cyan] {reasoning}\n"
            f"[cyan]子任务:[/cyan] {len(tasks)} 个",
            title="[dim]Plan[/dim]",
            border_style="cyan",
            box=box.SQUARE,
        ))
        table = Table.grid(padding=(0, 1))
        table.add_column(style="dim", width=4)
        table.add_column(style="green", width=12)
        table.add_column(style="white")
        for t in tasks:
            table.add_row(t.get("id", "?"), t.get("agent", "?"), t.get("name", ""))
        console.print(table)
    elif tool_name == "remember":
        console.print(Panel(
            f"[magenta]记住:[/magenta] {args.get('subject', '?')} {args.get('relation', '')} {args.get('obj', '')}",
            border_style="magenta",
            box=box.SQUARE,
        ))
    elif tool_name == "run_procedure":
        console.print(Panel(
            f"[cyan]执行流程:[/cyan] {args.get('name', '?')}\n[dim]{args.get('reason', '')}[/dim]",
            title="[dim]Procedure[/dim]",
            border_style="cyan",
            box=box.SQUARE,
        ))


def _show_result(result: TurnResult) -> None:
    """在终端显示对话结果。"""
    # 显示 dispatch 结果
    if result.dispatched_agent and result.agent_result:
        ar = result.agent_result
        status = "✅" if ar.success else "❌"
        console.print(Panel(
            f"[bold]{status} {ar.agent}[/bold] ({ar.elapsed:.1f}s)\n"
            f"{ar.summary or ar.output[:500]}",
            title="[dim]Agent 产出[/dim]",
            border_style="green" if ar.success else "red",
            box=box.SQUARE,
        ))

    # 显示 DAG 结果
    if result.dag_result:
        dr = result.dag_result
        color = "green" if dr.success else "red"
        status = "✅ 全部完成" if dr.success else f"❌ 部分失败 (完成 {sum(1 for t in dr.tasks if t.status.value=='completed')}/{len(dr.tasks)})"
        console.print(Panel(
            f"[bold]{status}[/bold] — 耗时 {dr.duration:.1f}s\n"
            f"{dr.summary}",
            title="[dim]DAG 执行[/dim]",
            border_style=color,
            box=box.SQUARE,
        ))

    # 显示记忆操作
    if result.facts_remembered:
        for f in result.facts_remembered:
            console.print(f"  [dim]📝 已记住: {f.subject} {f.relation} {f.obj}[/dim]")

    # 显示项目切换
    if result.project_changed:
        name, brief = result.project_changed
        console.print(f"  [blue]📁 项目: {name} — {brief}[/blue]")

    # 显示回复 (main agent 的总结)
    if result.reply_text:
        # 尝试用 Markdown 渲染
        try:
            md = Markdown(result.reply_text)
            console.print(Panel(md, title="[bold green]LLCode[/]", border_style="green"))
        except Exception:
            console.print(Panel(result.reply_text, title="[bold green]LLCode[/]", border_style="green"))


def interactive_chat(config: Config) -> int:
    """进入交互式对话模式。"""
    detected = detect_all()
    from .agents import save_detection
    save_detection(detected, config.memory_root_path.parent / "detection.json")

    memory = MemoryStore(config.memory_root_path)

    try:
        agent = MainAgent(config, memory, detected)
    except ValueError as e:
        console.print(f"[red]✗ 初始化失败: {e}[/red]")
        console.print("[yellow]请配置 llm.api_key，或安装并登录可执行的本地 codex。[/yellow]")
        return 1

    # 状态信息
    provider = config.active_provider()
    model_info = f"{provider.name}/{agent.model}" if provider else "(codex 本地)"
    console.print()
    console.print(Panel.fit(
        f"[bold cyan]LLCode v{__version__}[/bold cyan] — 个人 Agent 调度中心\n"
        f"[dim]项目:[/dim] {memory.core.current_project}\n"
        f"[dim]后端:[/dim] {agent.backend}  [dim]模型:[/dim] {model_info}\n"
        f"[dim]模式:[/dim] {agent.mode}  [dim]审批:[/dim] {config.orchestrator.approval_mode}\n"
        f"[dim]Agent:[/dim] {', '.join(agent.profiles.keys())}",
        border_style="cyan",
        box=box.ROUNDED,
    ))
    console.print()

    # 命令提示
    console.print("[dim]/help 查看命令  /quit 退出[/dim]\n")

    # 导入 readline 用于历史
    try:
        import readline  # noqa: F401 — 提供命令历史 (上/下箭头)
    except ImportError:
        pass

    # 主循环
    while True:
        try:
            user_input = Prompt.ask("[bold blue]┃ 你[/bold blue]").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\n[yellow]再见。[/yellow]")
            return 0

        if not user_input:
            continue

        # ── 内置命令 ──
        if user_input in ("/quit", "/exit", "/q"):
            console.print("[yellow]再见。[/yellow]")
            return 0

        if user_input == "/help":
            _show_help()
            continue

        if user_input == "/memory":
            _show_memory(memory)
            continue

        if user_input == "/recall":
            q = Prompt.ask("[dim]召回关键词[/dim]")
            console.print(memory.render_recall_for_prompt(q, memory.core.current_project))
            continue

        if user_input == "/agents":
            print_detection_table(detected)
            continue

        if user_input == "/mode":
            new_mode = Prompt.ask("[dim]分工确认模式[/dim]", default=agent.mode)
            if new_mode in ("auto", "manual"):
                agent.mode = new_mode
                console.print(f"[green]✓ 模式切换为 {new_mode}[/green]")
            continue

        if user_input == "/clear":
            console.clear()
            continue

        # ── 正常消息 ──
        console.print(Panel(
            Text(user_input),
            title="[bold blue]你[/]",
            border_style="blue",
            box=box.SQUARE,
        ))

        # 处理
        result = agent.chat(user_input, on_chunk=_on_chunk)
        console.print()
        _show_result(result)
        console.print()


def single_chat(config: Config, message: str) -> int:
    """单次消息模式 (发一句就退)。"""
    detected = detect_all()
    memory = MemoryStore(config.memory_root_path)

    try:
        agent = MainAgent(config, memory, detected)
    except ValueError as e:
        console.print(f"[red]✗ {e}[/red]")
        return 1

    result = agent.chat(message)
    _show_result(result)
    return 0 if result.reply_text else 1


def _on_chunk(chunk: str) -> None:
    """流式输出回调。"""
    console.print(chunk, end="")


def _show_help() -> None:
    """显示帮助信息。"""
    console.print(Panel.fit(
        "[bold]LLCode 命令帮助[/bold]\n\n"
        "[cyan]/help[/cyan]      — 显示此帮助\n"
        "[cyan]/memory[/cyan]    — 显示工作记忆 (L1)\n"
        "[cyan]/recall[/cyan]    — 召回记忆 (输入关键词)\n"
        "[cyan]/agents[/cyan]    — 显示可用子 Agent\n"
        "[cyan]/mode[/cyan]      — 切换分工确认模式 (auto/manual)\n"
        "[cyan]/clear[/cyan]     — 清屏\n"
        "[cyan]/quit[/cyan]      — 退出 (或 Ctrl+C)\n\n"
        "[dim]直接输入消息开始对话。复合任务自动拆解为子任务 DAG 执行。[/dim]",
        title="帮助",
        border_style="cyan",
    ))


def _show_memory(memory: MemoryStore) -> None:
    """显示记忆内容。"""
    from rich import box as rich_box
    core = memory.render_core_for_prompt()
    console.print(Panel(core or "(空)", title="L1 工作记忆", border_style="magenta"))
    facts = memory._load_all_facts()[:8]  # noqa: SLF001
    if facts:
        lines = [f"  - {f.subject} {f.relation} {f.obj}" for f in facts]
        console.print(Panel("\n".join(lines), title="L3 已知事实", border_style="magenta"))
    events = memory._load_all_episodic()[-5:]  # noqa: SLF001
    if events:
        lines = []
        for e in events:
            status = "✅" if e.success else "❌"
            lines.append(f"  [{e.timestamp[:16]}] {status} {e.action}")
        console.print(Panel("\n".join(lines), title="L2 最近事件", border_style="magenta"))