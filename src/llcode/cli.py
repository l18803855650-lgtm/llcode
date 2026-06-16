"""LLCode v0.3 CLI-first entrypoint."""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table

from .agents import AgentRunResult, detect_all, print_detection_table, save_detection
from .agents.runner import AgentAdapter, adapter_for, run_adapter
from .config import (
    CONFIG_DIR, PROJECT_ROOT, Config, LLMProvider,
    is_real_llm_api_key, load_config, save_provider_to_config, test_llm_connection,
)
from .daemon import daemon_status, is_running, start_daemon, stop_daemon
from .feishu import load_feishu_state
from .memory import MemoryStore
from .orchestrator import MainAgent, RunRecorder, SubTask, TaskStatus, execute_plan
from .ui import run_ui

console = Console()


def banner() -> None:
    console.print(
        Panel.fit(
            "[bold cyan]LLCode[/bold cyan] v0.3 - CLI-first 本地 Agent 调度器\n"
            "[dim]init | check | run | agents | models | memory | chat | start | ui[/dim]",
            border_style="cyan",
        )
    )


def init_memory(cfg: Config, project: str | None = None) -> MemoryStore:
    store = MemoryStore(cfg.memory_root_path)
    if not store.core.user_profile:
        store.core.user_profile = "Windows 用户, 使用中文"
    if project:
        store.core.current_project = project
        if not store.core.project_brief:
            store.core.project_brief = "LLCode project"
    store.save_core()
    return store


def _path_from_config(value: str) -> Path:
    p = Path(value)
    if not p.is_absolute():
        p = PROJECT_ROOT / p
    return p


def _config_warning(cfg: Config) -> str | None:
    if not is_real_llm_api_key(cfg.llm.api_key):
        return "未配置真实 llm.api_key；主 Agent 会尝试使用本地 codex 兜底。若 codex 不可用，chat/飞书回复不可用。"
    return None


def cmd_init(args: argparse.Namespace) -> int:
    target = Path(args.path) if args.path else CONFIG_DIR / "local.yaml"
    if not target.is_absolute():
        target = PROJECT_ROOT / target
    if target.exists() and not args.force:
        console.print(f"[yellow]已存在:[/yellow] {target}")
        console.print("如需覆盖请加 --force。")
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    text = """# LLCode local config. Do not commit this file.
llm:
  api_key: "sk-REPLACE_WITH_YOUR_KEY"
  base_url: "https://api.openai.com/v1"
  model: "gpt-4o-mini"

# v0.3: 多 LLM 提供商 (优先于旧式 llm 字段)
# 使用 llcode models add 添加, 或直接在此填写。
providers: {}
  # deepseek:
  #   base_url: "https://api.deepseek.com/v1"
  #   api_key: "sk-xxx"
  #   model: "deepseek-chat"
  #   max_tokens: 64000

agents:
  codex:
    command: "codex exec -c service_tier=\\"fast\\" --skip-git-repo-check --sandbox workspace-write --json --output-last-message {outfile} {prompt}"
    timeout: 300
  claude:
    command: "claude -p --output-format json {prompt}"
    timeout: 300
  antigravity:
    command: "agy -p {prompt}"
    timeout: 300
  opencode:
    command: "opencode run {prompt}"
    timeout: 300

memory:
  root: "./data/memory"
  recall_top_k: 8
  context_max_messages: 20
  context_compress_threshold: 16000

runtime:
  runs_root: "./data/runs"
  project_root: "./data/memory/projects"

feishu:
  # Prefer llcode ui -> scan pairing. Credentials are filled automatically.
  app_id: ""
  app_secret: ""
  encrypt_key: ""
  verification_token: ""
  domain: "https://open.feishu.cn"
  enabled: false
  auto_reply: true
  project: "llcode"
  mode: "chat"
  scopes: []

ui:
  host: "127.0.0.1"
  port: 8765
  open_browser: true

orchestrator:
  max_concurrency: 3
  default_mode: "auto"
  main_backend: "auto"
  main_local_agent: "codex"
  main_provider: ""
"""
    target.write_text(text, encoding="utf-8")
    console.print(f"[green]已生成配置:[/green] {target}")
    console.print("请把 llm.api_key 替换成真实值；不要提交 config/local.yaml。")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    detected = detect_all()
    save_detection(detected, cfg.memory_root_path.parent / "detection.json")
    payload = {name: info.to_dict() for name, info in detected.items()}
    if args.json:
        console.file.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    else:
        print_detection_table(detected)
        warning = _config_warning(cfg)
        if warning:
            console.print(f"[yellow]{warning}[/yellow]")
    return 0


def cmd_agents_list(args: argparse.Namespace) -> int:
    detected = detect_all()
    if args.json:
        console.file.write(json.dumps({k: v.to_dict() for k, v in detected.items()}, ensure_ascii=False, indent=2) + "\n")
    else:
        print_detection_table(detected)
    return 0


def cmd_memory_recall(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    memory = init_memory(cfg, args.project)
    console.print(memory.render_recall_for_prompt(args.query, args.project or memory.core.current_project, cfg.memory.recall_top_k))
    return 0


def cmd_memory_reindex(args: argparse.Namespace) -> int:
    """给老记忆 (无 embedding 字段) 补算向量, 升级到 Phase 1 向量检索。"""
    from .memory.embedder import embed_text

    cfg = load_config(args.config)
    memory = init_memory(cfg, None)

    # episodic
    events = memory._load_all_episodic()  # noqa: SLF001
    ep_total = len(events)
    ep_updated = 0
    if events:
        with memory._episodic_path.open("w", encoding="utf-8") as f:  # noqa: SLF001
            for e in events:
                if e.embedding is None:
                    e.embedding = embed_text(e.text)
                    ep_updated += 1
                f.write(json.dumps(asdict(e), ensure_ascii=False) + "\n")

    # semantic
    facts = memory._load_all_facts()  # noqa: SLF001
    sf_total = len(facts)
    sf_updated = 0
    if facts:
        with memory._semantic_path.open("w", encoding="utf-8") as f:  # noqa: SLF001
            for fac in facts:
                if fac.embedding is None:
                    fac.embedding = embed_text(f"{fac.subject} {fac.relation} {fac.obj}")
                    sf_updated += 1
                f.write(json.dumps(asdict(fac), ensure_ascii=False) + "\n")

    from dataclasses import asdict as _asdict  # noqa: F401 (legacy alias)
    console.print(f"[green]✓ 记忆索引完成[/green]")
    console.print(f"  情景事件: {ep_updated}/{ep_total} 条补了向量")
    console.print(f"  语义事实: {sf_updated}/{sf_total} 条补了向量")
    return 0


def _runs_root(cfg: Config) -> Path:
    return _path_from_config(cfg.runtime.runs_root)


def _build_simple_plan(task: str, mode: str, detected: dict) -> list[SubTask]:
    """Deterministic v0.2 planner used by CLI run.

    It avoids requiring an LLM key for plan-mode validation. The chat/main-agent
    path can still do LLM function-calling for richer decomposition.
    """
    planner = "claude" if _is_runnable(detected, "claude") else "codex"
    implementer = "codex" if _is_runnable(detected, "codex") else planner
    if mode == "plan":
        return [
            SubTask(
                "t1",
                "只读分析与实施计划",
                f"只读分析任务并给出实施计划，不修改文件。任务: {task}",
                planner,
                [],
            )
        ]
    if planner == implementer:
        return [
            SubTask(
                "t1",
                "执行任务",
                f"执行任务并输出结果摘要。任务: {task}",
                implementer,
                [],
            )
        ]
    return [
        SubTask(
            "t1",
            "方案拆解",
            f"分析任务并输出清晰执行方案。任务: {task}",
            planner,
            [],
        ),
        SubTask(
            "t2",
            "执行实现",
            f"根据上游方案执行任务。任务: {task}",
            implementer,
            ["t1"],
        ),
    ]


def _is_runnable(detected: dict, name: str) -> bool:
    info = detected.get(name)
    return bool(info and info.found and info.non_interactive_ok and info.status in ("ready", "warning"))


def _adapter_for_task(agent: str, cfg: Config) -> AgentAdapter:
    ac = cfg.agents.get(agent)
    if ac:
        return adapter_for(
            agent,
            command_template=ac.command or None,
            cwd=ac.cwd or None,
            timeout=ac.timeout,
            env=ac.env,
        )
    return adapter_for(agent)


def _run_task_with_context(
    agent: str,
    task_desc: str,
    context: str | None,
    *,
    cfg: Config,
    recorder: RunRecorder,
) -> AgentRunResult:
    prompt = task_desc
    if context:
        prompt = f"{task_desc}\n\n上游上下文:\n{context}"
    adapter = _adapter_for_task(agent, cfg)
    return run_adapter(
        adapter,
        prompt,
        on_chunk=lambda chunk: recorder.event("output", message=chunk, agent=agent),
    )


def cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    warning = _config_warning(cfg)
    if warning and args.mode == "build":
        console.print(f"[yellow]{warning}[/yellow]")

    detected = detect_all()
    save_detection(detected, cfg.memory_root_path.parent / "detection.json")
    project = args.project or "global"
    memory = init_memory(cfg, project)
    tasks = _build_simple_plan(args.task, args.mode, detected)
    recorder = RunRecorder(_runs_root(cfg))
    recorder.write_plan(task=args.task, mode=args.mode, project=project, tasks=tasks)

    console.print(f"[cyan]run_id:[/cyan] {recorder.run_id}")
    console.print(f"[cyan]project:[/cyan] {project}")
    console.print(f"[cyan]mode:[/cyan] {args.mode}")

    if args.mode == "plan":
        tasks[0].status = TaskStatus.RUNNING
        recorder.event("started", task=tasks[0], message="plan-only run started")
        tasks[0].status = TaskStatus.COMPLETED
        recorder.event("completed", task=tasks[0], message="plan written; no sub-agents executed")
        recorder.write_summary(task=args.task, mode=args.mode, project=project, tasks=tasks)
        memory.add_episodic(
            project=project,
            user_message=args.task,
            agents=["self"],
            action="plan-only run",
            result=f"计划已写入 {recorder.plan_path}",
            success=True,
        )
        console.print(f"[green]计划已生成:[/green] {recorder.plan_path}")
        console.print(f"[green]摘要:[/green] {recorder.summary_path}")
        return 0

    runnable_tasks = [t for t in tasks if _is_runnable(detected, t.agent)]
    if len(runnable_tasks) != len(tasks):
        missing = [t.agent for t in tasks if not _is_runnable(detected, t.agent)]
        console.print(f"[red]不可执行 agent:[/red] {', '.join(sorted(set(missing)))}")
        recorder.write_summary(task=args.task, mode=args.mode, project=project, tasks=tasks)
        return 1

    result = execute_plan(
        tasks,
        lambda a, t, c: _run_task_with_context(a, t, c, cfg=cfg, recorder=recorder),
        max_concurrency=cfg.orchestrator.max_concurrency,
        on_event=lambda event, subtask: recorder.event(event, task=subtask, message=subtask.error),
    )
    recorder.write_summary(task=args.task, mode=args.mode, project=project, tasks=tasks, result=result)
    memory.add_episodic(
        project=project,
        user_message=args.task,
        agents=[t.agent for t in tasks],
        action="build run",
        result=result.summary,
        success=result.success,
    )
    console.print(f"[green]运行目录:[/green] {recorder.path}")
    return 0 if result.success else 1


def cmd_chat(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    detected = detect_all()
    save_detection(detected, cfg.memory_root_path.parent / "detection.json")
    memory = init_memory(cfg, args.project)

    try:
        agent = MainAgent(cfg, memory, detected)
    except ValueError as e:
        console.print(f"[red]初始化失败: {e}[/red]")
        console.print("[yellow]请配置 llm.api_key，或安装并登录可执行的本地 codex。[/yellow]")
        return 1

    console.print(
        f"[green][OK] 就绪。[/green] 当前项目: [bold]{memory.core.current_project}[/bold] "
        f"后端: {agent.backend} 模型: {agent.model or '(codex 本地)'} 分工确认: {agent.mode}"
    )
    if args.message:
        result = agent.chat(args.message)
        return 0 if result.reply_text else 1

    console.print("[dim]输入消息与主 agent 对话; /memory /recall /agents /mode /quit[/dim]\n")
    while True:
        try:
            user_input = Prompt.ask("[bold blue]你[/bold blue]").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]再见。[/dim]")
            return 0
        if not user_input:
            continue
        if user_input in ("/quit", "/exit", "/q"):
            console.print("[dim]再见。[/dim]")
            return 0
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
            new_mode = Prompt.ask("分工确认模式 (auto/manual)", default=agent.mode)
            if new_mode in ("auto", "manual"):
                agent.mode = new_mode
            continue
        agent.chat(user_input)
        console.print()


def cmd_models_list(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    if not cfg.providers:
        console.print("[yellow]未配置任何 LLM 提供商[/yellow]")
        console.print("使用 [bold]llcode models add[/bold] 添加，或直接在 config/local.yaml 的 providers 字段填写。")
        return 0

    table = Table(title="LLM 提供商", show_header=True, header_style="bold cyan")
    table.add_column("名称", style="white")
    table.add_column("API Key", style="dim")
    table.add_column("Base URL", style="dim", overflow="fold")
    table.add_column("模型", style="green")
    table.add_column("上下文长度", style="dim")
    table.add_column("状态", style="white")

    for name, p in cfg.providers.items():
        key_status = "✅ 真实" if p.is_real_key else "❌ 占位符/空"
        active = " (活跃)" if name == cfg.orchestrator.main_provider or (
            not cfg.orchestrator.main_provider and p.is_real_key and
            name == next((n for n, pr in cfg.providers.items() if pr.is_real_key), "")
        ) else ""
        table.add_row(
            name + active,
            key_status,
            p.base_url[:50],
            p.model,
            str(p.max_tokens),
            "✅" if p.is_real_key else "⚠️",
        )

    # 旧式 llm 字段
    if is_real_llm_api_key(cfg.llm.api_key):
        table.add_row("default (旧式)", "✅ 真实", cfg.llm.base_url[:50], cfg.llm.model, "-", "✅")

    console.print(table)

    active = cfg.active_provider()
    if active:
        console.print(f"\n[green]当前活跃提供商: {active.name} ({active.model})[/green]")
    else:
        console.print("\n[yellow]无可用 LLM 提供商，主 Agent 将使用本地 codex 兜底[/yellow]")
    return 0


def cmd_models_add(args: argparse.Namespace) -> int:
    name = args.name
    base_url = args.base_url or Prompt.ask("Base URL", default="https://api.openai.com/v1")
    api_key = args.api_key or Prompt.ask("API Key")
    model = args.model or Prompt.ask("模型", default="gpt-4o-mini")
    max_tokens = int(args.max_tokens or Prompt.ask("上下文长度 (tokens)", default="128000"))

    provider = LLMProvider(name=name, base_url=base_url, api_key=api_key, model=model, max_tokens=max_tokens)

    # 连接测试
    console.print(f"\n[cyan]测试连接 {name} ({base_url}) ...[/cyan]")
    ok, msg = test_llm_connection(provider)
    console.print(msg)

    if not ok:
        confirm = Prompt.ask("连接失败，仍要保存？", choices=["y", "n"], default="n")
        if confirm == "n":
            return 1

    # 保存到 local.yaml
    path = save_provider_to_config(provider, args.config)
    console.print(f"[green]提供商 {name} 已保存到 {path}[/green]")
    return 0


def cmd_models_test(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    name = args.name

    if name and name in cfg.providers:
        provider = cfg.providers[name]
    elif name == "default" and is_real_llm_api_key(cfg.llm.api_key):
        provider = LLMProvider(name="default", base_url=cfg.llm.base_url, api_key=cfg.llm.api_key, model=cfg.llm.model)
    else:
        # 测试所有
        providers_to_test = list(cfg.providers.values())
        if is_real_llm_api_key(cfg.llm.api_key):
            providers_to_test.append(LLMProvider(name="default", base_url=cfg.llm.base_url, api_key=cfg.llm.api_key, model=cfg.llm.model))
        if not providers_to_test:
            console.print("[yellow]无可测试的提供商[/yellow]")
            return 1
        for p in providers_to_test:
            ok, msg = test_llm_connection(p)
            console.print(msg)
        return 0

    ok, msg = test_llm_connection(provider)
    console.print(msg)
    return 0 if ok else 1


def cmd_start(args: argparse.Namespace) -> int:
    """启动 LLCode 守护进程 (飞书桥 + Web UI)。"""
    # 如果指定了 --foreground 或没有 --detach, 则前台运行
    foreground = getattr(args, "foreground", False)

    if foreground:
        cfg = load_config(args.config)
        console.print("[cyan]前台模式启动 LLCode...[/cyan]")
        console.print(f"[cyan]Web UI:[/cyan] http://{cfg.ui.host}:{cfg.ui.port}")

        # 预检测 Agent
        detected = detect_all()
        save_detection(detected, cfg.memory_root_path.parent / "detection.json")

        # 显示活跃提供商
        provider = cfg.active_provider()
        if provider:
            console.print(f"[green]LLM 提供商: {provider.name} ({provider.model})[/green]")
        else:
            console.print("[yellow]无 LLM 提供商，将使用本地 codex 兜底[/yellow]")

        # 启动 UI (内含飞书桥) — 前台阻塞运行
        run_ui(cfg, PROJECT_ROOT, config_path=args.config)
        return 0

    # 后台守护进程模式
    result = start_daemon(args.config)
    return result


def cmd_stop(args: argparse.Namespace) -> int:
    """停止 LLCode 守护进程。"""
    result = stop_daemon()
    return result


def cmd_status(args: argparse.Namespace) -> int:
    """显示 LLCode 状态。"""
    cfg = load_config(args.config)
    detected = detect_all()

    console.print(Panel("LLCode 状态", border_style="cyan"))

    # 守护进程状态
    dstatus = daemon_status()
    if dstatus["running"]:
        console.print(f"[green]守护进程: 运行中 (PID: {dstatus['pid']})[/green]")
        console.print(f"  日志: {dstatus['log_file']}")
    else:
        console.print("[yellow]守护进程: 未运行[/yellow]")
        console.print("  使用 [bold]llcode start[/bold] 启动")

    # 提供商
    provider = cfg.active_provider()
    if provider:
        console.print(f"[green]LLM 提供商: {provider.name} / {provider.model} / {provider.base_url}[/green]")
    else:
        console.print("[yellow]LLM 提供商: 无 (codex 本地兜底)[/yellow]")

    # Agent 检测
    print_detection_table(detected)

    # 飞书状态
    state = load_feishu_state(PROJECT_ROOT / "data" / "feishu_state.json")
    if cfg.feishu.app_id:
        console.print(f"[green]飞书: 已配置 (App ID: {cfg.feishu.app_id[:8]}...)[/green]")
        console.print(f"  连接: {'已连接' if state.connected else '未连接'}")
    else:
        console.print("[yellow]飞书: 未配置[/yellow]")

    # 记忆
    memory = MemoryStore(cfg.memory_root_path)
    console.print(f"[cyan]当前项目: {memory.core.current_project}[/cyan]")
    console.print(f"  用户画像: {memory.core.user_profile or '(空)'}")

    return 0


def _show_memory(memory: MemoryStore) -> None:
    console.print(Panel(memory.render_core_for_prompt() or "(空)", title="L1 工作记忆"))
    facts = memory._load_all_facts()  # noqa: SLF001
    if facts:
        from rich.table import Table

        t = Table(title="L3 语义记忆", show_header=True)
        t.add_column("主体")
        t.add_column("关系")
        t.add_column("客体")
        t.add_column("时间")
        for f in facts:
            t.add_row(f.subject, f.relation, f.obj, f.created_at[:10])
        console.print(t)
    events = memory._load_all_episodic()  # noqa: SLF001
    if events:
        console.print(f"\n[dim]L2 情景记忆: 共 {len(events)} 条事件 (最近 5 条)[/dim]")
        for e in events[-5:]:
            console.print(f"  [{e.timestamp[:16]}] {e.action[:60]} -> {e.result[:40]}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="llcode", description="LLCode v0.3 CLI-first 本地 Agent 调度器")
    parser.add_argument("--config", default=None, help="指定配置文件路径")
    sub = parser.add_subparsers(dest="command")

    # ── init ──
    p_init = sub.add_parser("init", help="生成 config/local.yaml")
    p_init.add_argument("--path", default=None, help="输出配置路径")
    p_init.add_argument("--force", action="store_true", help="覆盖已有文件")
    p_init.set_defaults(func=cmd_init)

    # ── check ──
    p_check = sub.add_parser("check", help="检测本机 agent")
    p_check.add_argument("--json", action="store_true", help="输出 JSON")
    p_check.set_defaults(func=cmd_check)

    # ── run ──
    p_run = sub.add_parser("run", help="运行 plan/build 调度闭环")
    p_run.add_argument("task", help="任务描述")
    p_run.add_argument("--mode", choices=["plan", "build"], default="plan", help="plan 只规划; build 执行")
    p_run.add_argument("--project", default="global", help="项目名")
    p_run.set_defaults(func=cmd_run)

    # ── agents ──
    p_agents = sub.add_parser("agents", help="agent 管理")
    agents_sub = p_agents.add_subparsers(dest="agents_command")
    p_agents_list = agents_sub.add_parser("list", help="列出本机 agent")
    p_agents_list.add_argument("--json", action="store_true", help="输出 JSON")
    p_agents_list.set_defaults(func=cmd_agents_list)

    # ── models ──
    p_models = sub.add_parser("models", help="LLM 提供商管理")
    models_sub = p_models.add_subparsers(dest="models_command")
    p_models_list = models_sub.add_parser("list", help="列出已配置的 LLM 提供商")
    p_models_list.set_defaults(func=cmd_models_list)
    p_models_add = models_sub.add_parser("add", help="添加 LLM 提供商")
    p_models_add.add_argument("name", help="提供商名称 (如 deepseek, openai, zhipu)")
    p_models_add.add_argument("--base-url", default=None, help="API Base URL")
    p_models_add.add_argument("--api-key", default=None, help="API Key")
    p_models_add.add_argument("--model", default=None, help="模型名")
    p_models_add.add_argument("--max-tokens", default=None, help="上下文长度 (tokens)")
    p_models_add.set_defaults(func=cmd_models_add)
    p_models_test = models_sub.add_parser("test", help="测试 LLM 提供商连接")
    p_models_test.add_argument("name", nargs="?", default=None, help="提供商名称 (空=测试全部)")
    p_models_test.set_defaults(func=cmd_models_test)

    # ── memory ──
    p_memory = sub.add_parser("memory", help="记忆工具")
    memory_sub = p_memory.add_subparsers(dest="memory_command")
    p_recall = memory_sub.add_parser("recall", help="召回记忆")
    p_recall.add_argument("query", help="关键词")
    p_recall.add_argument("--project", default="global", help="项目名")
    p_recall.set_defaults(func=cmd_memory_recall)
    p_reindex = memory_sub.add_parser("reindex", help="给老记忆补向量 (升级到 Phase 1 向量检索)")
    p_reindex.set_defaults(func=cmd_memory_reindex)

    # ── chat ──
    p_chat = sub.add_parser("chat", help="进入主 Agent 对话")
    p_chat.add_argument("message", nargs="?", help="单次消息")
    p_chat.add_argument("--project", default=None, help="项目名")
    p_chat.set_defaults(func=cmd_chat)

    # ── start ──
    p_start = sub.add_parser("start", help="启动 LLCode 守护进程 (飞书桥 + Web UI)")
    p_start.add_argument("--foreground", "-f", action="store_true", help="前台运行 (不 fork 后台进程)")
    p_start.set_defaults(func=cmd_start)

    # ── stop ──
    p_stop = sub.add_parser("stop", help="停止 LLCode 守护进程")
    p_stop.set_defaults(func=cmd_stop)

    # ── status ──
    p_status = sub.add_parser("status", help="显示 LLCode 状态")
    p_status.set_defaults(func=cmd_status)

    # ── ui ── (兼容旧命令, 等同于 start)
    p_ui = sub.add_parser("ui", help="启动本地 Web 控制台 (等同 start)")
    p_ui.set_defaults(func=cmd_start)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        banner()
        parser.print_help()
        return 0
    if args.command in ("agents", "memory", "models") and not hasattr(args, "func"):
        parser.parse_args([args.command, "--help"])
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
