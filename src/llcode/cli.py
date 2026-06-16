"""LLCode CLI 入口 — Phase 0 验证。

跑通: 启动检测 → 加载/初始化记忆 → 进交互对话 → 主 agent 决策(自答/派子agent) → 写记忆。

用法:
    python -m llcode.cli
    python -m llcode.cli "让 codex 写一个 hello world 函数"
    python -m llcode.cli --check   # 只做环境检测
"""
from __future__ import annotations

import sys
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt

from .config import load_config, Config
from .agents import detect_all, print_detection_table, save_detection
from .memory import MemoryStore
from .orchestrator import MainAgent, SubTask, execute_plan, TaskStatus

console = Console()


def banner() -> None:
    console.print(
        Panel.fit(
            "[bold cyan]LLCode[/bold cyan] — 个人主 Agent 调度系统\n"
            "[dim]主 agent 调度本机 codex/claude/zcode/antigravity · 五层记忆[/dim]",
            border_style="cyan",
        )
    )


def init_memory(cfg: Config) -> MemoryStore:
    store = MemoryStore(cfg.memory_root_path)
    # 首次运行: 初始化默认工作记忆
    if not store.core.user_profile:
        store.core.user_profile = "Windows 用户, 使用中文"
        store.save_core()
    return store


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="llcode", description="LLCode 主 Agent")
    parser.add_argument("message", nargs="?", help="单次消息(不进交互模式)")
    parser.add_argument("--check", action="store_true", help="仅做环境检测后退出")
    parser.add_argument("--config", default=None, help="指定配置文件路径")
    args = parser.parse_args(argv)

    banner()

    # 1. 加载配置
    try:
        cfg = load_config(args.config)
    except Exception as e:
        console.print(f"[red]配置加载失败: {e}[/red]")
        return 1

    # 2. 自动检测本机 agent
    console.print("\n[bold]扫描本机 agent...[/bold]")
    detected = detect_all()
    print_detection_table(detected)
    save_detection(detected, cfg.memory_root_path.parent / "detection.json")

    if args.check:
        return 0

    # 3. 记忆
    memory = init_memory(cfg)

    # 4. 主 agent
    try:
        agent = MainAgent(cfg, memory, detected)
    except ValueError as e:
        console.print(f"\n[red]初始化失败: {e}[/red]")
        console.print(
            "[yellow]提示: 复制 config/config.example.yaml 为 config/local.yaml, "
            "填入 llm.api_key。[/yellow]"
        )
        return 1

    console.print(
        f"\n[green]✓ 就绪。[/green] 当前项目: [bold]{memory.core.current_project}[/bold]"
        f"  模型: {cfg.llm.model}  模式: [bold]{agent.mode}[/bold]"
    )
    console.print("[dim]输入消息与主 agent 对话; /memory 查看记忆; /mode 切换模式; /plan 测试DAG; /quit 退出。[/dim]\n")

    # 5. 单次模式
    if args.message:
        result = agent.chat(args.message)
        console.print()
        return 0 if result.reply_text else 1

    # 6. 交互模式
    while True:
        try:
            user_input = Prompt.ask("[bold blue]你[/bold blue]")
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]再见。[/dim]")
            break
        user_input = user_input.strip()
        if not user_input:
            continue
        if user_input in ("/quit", "/exit", "/q"):
            console.print("[dim]再见。[/dim]")
            break
        if user_input == "/memory":
            _show_memory(memory)
            continue
        if user_input == "/recall":
            q = Prompt.ask("召回关键词")
            console.print(memory.render_recall_for_prompt(q, memory.core.current_project))
            continue
        if user_input == "/agents":
            print_detection_table(detected)
            continue
        if user_input == "/mode":
            console.print(f"当前模式: [bold]{agent.mode}[/bold]")
            new_mode = Prompt.ask("切换为 (auto/manual)", default=agent.mode)
            if new_mode in ("auto", "manual"):
                agent.mode = new_mode
                console.print(f"[green]已切换为 {new_mode} 模式[/green]")
            continue
        if user_input == "/plan":
            _test_dag_plan(memory)
            continue

        agent.chat(user_input)
        console.print()

    return 0


def _show_memory(memory: MemoryStore) -> None:
    console.print(Panel(memory.render_core_for_prompt() or "(空)", title="L1 工作记忆"))
    facts = memory._load_all_facts()  # noqa: SLF001
    if facts:
        from rich.table import Table

        t = Table(title="L3 语义记忆", show_header=True)
        t.add_column("主体"); t.add_column("关系"); t.add_column("客体"); t.add_column("时间")
        for f in facts:
            t.add_row(f.subject, f.relation, f.obj, f.created_at[:10])
        console.print(t)
    events = memory._load_all_episodic()  # noqa: SLF001
    if events:
        console.print(f"\n[dim]L2 情景记忆: 共 {len(events)} 条事件 (最近 5 条)[/dim]")
        for e in events[-5:]:
            console.print(f"  [{e.timestamp[:16]}] {e.action[:60]} → {e.result[:40]}")


def _test_dag_plan(memory: MemoryStore) -> None:
    """测试 DAG 执行(不依赖 LLM, 用 mock runner)。"""
    from .agents import AgentRunResult
    import time

    console.print("\n[bold]DAG 执行测试(模拟)[/bold]")
    tasks = [
        SubTask("t1", "架构设计", "设计系统架构", "claude", []),
        SubTask("t2", "后端实现", "实现后端 API", "codex", ["t1"]),
        SubTask("t3", "前端实现", "实现前端 UI", "antigravity", ["t1"]),
        SubTask("t4", "集成测试", "前后端集成", "claude", ["t2", "t3"]),
    ]

    order: list[str] = []
    def mock_runner(agent: str, task: str, ctx: str | None) -> AgentRunResult:
        time.sleep(0.1)
        order.append(agent)
        return AgentRunResult(agent=agent, success=True, summary=f"{agent} 完成")

    result = execute_plan(tasks, mock_runner, max_concurrency=2)
    console.print(f"\n[green]执行完成: {result.summary}[/green]")
    console.print(f"执行顺序: {' → '.join(order)}")


if __name__ == "__main__":
    sys.exit(main())
