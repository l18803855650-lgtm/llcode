"""LLCode CLI entrypoint."""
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

from . import __version__

from .agents import AgentRunResult, detect_all, print_detection_table, save_detection
from .agents.runner import AgentAdapter, adapter_for, run_adapter
from .config import (
    CONFIG_DIR, PROJECT_ROOT, Config, LLMProvider,
    is_real_llm_api_key, load_config, save_provider_to_config, test_llm_connection,
)
from .daemon import daemon_status, is_running, start_daemon, stop_daemon
from .feishu import load_feishu_state
from .install_cmds import cmd_doctor, cmd_upgrade, run_init_wizard
from .memory import MemoryStore
from .orchestrator import MainAgent, RunRecorder, SubTask, TaskStatus, execute_plan

console = Console()


def banner() -> None:
    console.print(
        Panel.fit(
            f"[bold cyan]LLCode[/bold cyan] v{__version__} - 个人 Agent 调度中心\n"
            "[dim]chat | start | stop | status | agents | models | memory | run | init | check[/dim]",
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
    if target.exists() and not args.force and not getattr(args, "wizard", False):
        console.print(f"[yellow]已存在:[/yellow] {target}")
        console.print("如需覆盖请加 --force, 或加 --wizard 进入交互式向导。")
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    text = (CONFIG_DIR / "config.example.yaml").read_text(encoding="utf-8")
    if not target.exists() or args.force:
        target.write_text(text, encoding="utf-8")
        console.print(f"[green]已生成配置:[/green] {target}")

    if getattr(args, "wizard", False):
        return run_init_wizard(target)

    console.print("请把 llm.api_key 替换成真实值；不要提交 config/local.yaml。")
    console.print("[dim]提示：跑 [bold]llcode init --wizard[/bold] 进入交互式向导，自动填写并测试 provider。[/dim]")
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
    events = memory.list_events()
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
    facts = memory.list_facts()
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


def cmd_procedure_add(args: argparse.Namespace) -> int:
    """添加一个可复用流程。"""
    cfg = load_config(args.config)
    from .memory.procedure import Procedure, ProcedureStep, ProcedureStore

    store = ProcedureStore(cfg.memory_root_path)

    # 从参数或交互式输入
    name = args.name or Prompt.ask("流程名称", default="my-procedure")
    description = args.description or Prompt.ask("描述", default="")
    tags_str = args.tags or Prompt.ask("标签 (逗号分隔)", default="")
    tags = [t.strip() for t in tags_str.split(",") if t.strip()]

    # 解析步骤
    steps: list[ProcedureStep] = []
    if args.steps:
        for i, s in enumerate(args.steps):
            parts = s.split(":", 1)
            agent = parts[0].strip() if parts else "codex"
            task = parts[1].strip() if len(parts) > 1 else s
            steps.append(ProcedureStep(id=f"s{i+1}", agent=agent, task=task))
    else:
        console.print("\n[dim]输入步骤 (空行结束):[/dim]")
        i = 0
        while True:
            line = Prompt.ask(f"  步骤 {i+1} (agent: task)", default="")
            if not line:
                break
            parts = line.split(":", 1)
            agent = parts[0].strip() if parts else "codex"
            task = parts[1].strip() if len(parts) > 1 else line
            steps.append(ProcedureStep(id=f"s{i+1}", agent=agent, task=task))
            i += 1

    if not steps:
        console.print("[red]至少需要一个步骤[/red]")
        return 1

    # 触发关键词
    trigger_str = args.trigger or Prompt.ask("触发关键词 (逗号分隔)", default="")
    triggers = [t.strip() for t in trigger_str.split(",") if t.strip()]

    proc = Procedure(
        name=name,
        description=description,
        tags=tags,
        steps=steps,
        trigger_patterns=triggers,
    )
    store.add(proc)
    console.print(f"[green]✓ 流程 '{name}' 已添加 ({len(steps)} 个步骤)[/green]")
    return 0


def cmd_procedure_list(args: argparse.Namespace) -> int:
    """列出所有流程。"""
    cfg = load_config(args.config)
    from .memory.procedure import ProcedureStore

    store = ProcedureStore(cfg.memory_root_path)
    procs = store.list_all()

    if not procs:
        console.print("[yellow]暂无流程。使用 'llcode procedure add' 添加。[/yellow]")
        return 0

    table = Table(title="L4 程序记忆 — 流程清单", show_header=True, header_style="bold cyan")
    table.add_column("名称", style="white")
    table.add_column("描述", style="dim")
    table.add_column("步骤", style="green")
    table.add_column("使用", style="yellow")
    table.add_column("标签", style="magenta")

    for p in procs:
        step_info = ", ".join(f"{s.agent}" for s in p.steps)
        tags = ", ".join(p.tags[:3]) if p.tags else "-"
        table.add_row(p.name, p.description[:40], f"{len(p.steps)}步 [{step_info}]", str(p.usage_count), tags)

    console.print(table)
    return 0


def cmd_procedure_show(args: argparse.Namespace) -> int:
    """显示一个流程的详情。"""
    cfg = load_config(args.config)
    from .memory.procedure import ProcedureStore

    store = ProcedureStore(cfg.memory_root_path)
    proc = store.get(args.name)
    if not proc:
        console.print(f"[red]流程 '{args.name}' 不存在[/red]")
        return 1

    from rich.markdown import Markdown
    md_path = store._md_path(args.name)
    if md_path.exists():
        md = Markdown(md_path.read_text(encoding="utf-8"))
        console.print(md)
    else:
        console.print(f"[red]找不到文件 {md_path}[/red]")
    return 0


def cmd_procedure_run(args: argparse.Namespace) -> int:
    """执行一个流程。"""
    cfg = load_config(args.config)
    from .memory.procedure import ProcedureStore

    store = ProcedureStore(cfg.memory_root_path)
    proc = store.get(args.name)
    if not proc:
        console.print(f"[red]流程 '{args.name}' 不存在[/red]")
        return 1

    console.print(f"[cyan]执行流程 '{proc.name}' ({len(proc.steps)} 步)...[/cyan]")
    subtasks = store.to_subtasks(proc)

    def runner(agent: str, task: str, context: str | None) -> AgentRunResult:
        full_task = f"{task}\n\n上游上下文:\n{context}" if context else task
        adapter = _adapter_for_task(agent, cfg)
        return run_adapter(adapter, full_task)

    result = execute_plan(
        subtasks,
        runner,
        max_concurrency=cfg.orchestrator.max_concurrency,
    )

    if result.success:
        store.increment_usage(args.name)
        console.print(f"[green]✓ 流程 '{args.name}' 执行成功 ({result.duration:.1f}s)[/green]")
    else:
        console.print(f"[red]✗ 流程 '{args.name}' 执行失败 ({result.duration:.1f}s)[/red]")

    return 0 if result.success else 1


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
    """进入交互式聊天或发送单条消息。"""
    cfg = load_config(args.config)
    from .tui import interactive_chat, single_chat
    if args.message:
        return single_chat(cfg, args.message)
    return interactive_chat(cfg)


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


def cmd_models_remove(args: argparse.Namespace) -> int:
    from .config import remove_provider_from_config
    path = remove_provider_from_config(args.name, args.config)
    console.print(f"[green]提供商 {args.name} 已从 {path} 删除[/green]")
    return 0


def cmd_models_use(args: argparse.Namespace) -> int:
    from .config import set_orchestrator_setting
    cfg = load_config(args.config)
    if args.name not in cfg.providers:
        console.print(f"[red]提供商 {args.name} 不存在。先用 'llcode models add' 添加。[/red]")
        return 1
    set_orchestrator_setting("main_provider", args.name, args.config)
    console.print(f"[green]主 Agent 已切换到提供商: {args.name}[/green]")
    return 0


def cmd_feishu_set(args: argparse.Namespace) -> int:
    from .config import update_feishu_config
    updates = {}
    if args.app_id:
        updates["app_id"] = args.app_id
    if args.app_secret:
        updates["app_secret"] = args.app_secret
    if args.encrypt_key:
        updates["encrypt_key"] = args.encrypt_key
    if not updates:
        console.print("[yellow]未提供任何字段。用 --app-id / --app-secret / --encrypt-key。[/yellow]")
        return 1
    path = update_feishu_config(updates, args.config)
    console.print(f"[green]飞书凭证已写入 {path}[/green]")
    console.print("启动长连接: [bold]llcode feishu start[/bold] 或在 [bold]llcode ui[/bold] 里操作。")
    return 0


def cmd_feishu_qr(args: argparse.Namespace) -> int:
    from .feishu import bot_applink
    cfg = load_config(args.config)
    url = args.url or bot_applink(cfg.feishu.app_id)
    if not url:
        console.print("[red]缺少 app_id, 且未提供 --url。先 llcode feishu set --app-id ...[/red]")
        return 1
    console.print(f"[cyan]扫码 URL:[/cyan] {url}")
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.make(fit=True)
        qr.print_ascii(invert=True)
    except Exception as e:  # noqa: BLE001
        console.print(f"[yellow]终端二维码渲染失败 ({e})。用浏览器打开上面的 URL 或 llcode ui。[/yellow]")
    return 0


def cmd_feishu_start(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    from .config import update_feishu_config
    from .feishu import FeishuBridge
    if not (cfg.feishu.app_id and cfg.feishu.app_secret):
        console.print("[red]缺少 app_id/app_secret。先 llcode feishu set ...[/red]")
        return 1
    update_feishu_config({"enabled": True}, args.config)
    data_dir = PROJECT_ROOT / "data"
    bridge = FeishuBridge(
        cfg,
        state_path=data_dir / "feishu_state.json",
        memory_factory=lambda _p: MemoryStore(cfg.memory_root_path),
        detection_path=data_dir / "detection.json",
    )
    status = bridge.start()
    if not status.running:
        console.print(f"[red]启动失败: {status.last_error}[/red]")
        return 1
    console.print("[green]飞书长连接已启动 (前台)。Ctrl+C 退出。[/green]")
    console.print(f"[dim]回复后端: {status.reply_backend} ({status.reply_detail})[/dim]")
    try:
        import time as _t
        while True:
            _t.sleep(1)
    except KeyboardInterrupt:
        bridge.stop()
        console.print("\n[yellow]已停止飞书长连接。[/yellow]")
    return 0


def cmd_feishu_status(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    state = load_feishu_state(PROJECT_ROOT / "data" / "feishu_state.json")
    console.print(Panel("飞书状态", border_style="cyan"))
    console.print(f"  app_id: {cfg.feishu.app_id or '(未配置)'}")
    console.print(f"  enabled: {cfg.feishu.enabled}")
    console.print(f"  connected: {state.connected}")
    if state.last_error:
        console.print(f"  [red]last_error: {state.last_error}[/red]")
    if state.events:
        console.print(f"  最近事件 ({len(state.events)} 条):")
        for e in state.events[-5:]:
            console.print(f"    [{e.get('timestamp', '')[:19]}] {e.get('type')}: {e.get('message', '')[:80]}")
    return 0


def cmd_start(args: argparse.Namespace) -> int:
    """启动 LLCode 守护进程 (飞书桥 + 本地 API 服务)。"""
    # 如果指定了 --foreground 或没有 --detach, 则前台运行
    foreground = getattr(args, "foreground", False)

    if foreground:
        cfg = load_config(args.config)
        console.print("[cyan]前台模式启动 LLCode...[/cyan]")
        console.print(f"[cyan]API:[/cyan] http://{cfg.ui.host}:{cfg.ui.port}")

        # 预检测 Agent
        detected = detect_all()
        save_detection(detected, cfg.memory_root_path.parent / "detection.json")

        # 显示活跃提供商
        provider = cfg.active_provider()
        if provider:
            console.print(f"[green]LLM 提供商: {provider.name} ({provider.model})[/green]")
        else:
            console.print("[yellow]无 LLM 提供商，将使用本地 codex 兜底[/yellow]")

        # 启动 API 服务 (内含飞书桥) — 前台阻塞运行
        from .ui import run_ui
        run_ui(cfg, PROJECT_ROOT, config_path=args.config)
        return 0

    # 后台守护进程模式
    result = start_daemon(args.config)
    return result


def cmd_ui(args: argparse.Namespace) -> int:
    """启动 LLCode 本地 API 服务。"""
    cfg = load_config(args.config)
    console.print("[cyan]启动 LLCode 本地 API 服务...[/cyan]")
    console.print(f"[cyan]API:[/cyan] http://{cfg.ui.host}:{cfg.ui.port}")

    detected = detect_all()
    save_detection(detected, cfg.memory_root_path.parent / "detection.json")

    from .ui import run_ui
    run_ui(cfg, PROJECT_ROOT, config_path=args.config)
    return 0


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
    facts = memory.list_facts()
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
    events = memory.list_events()
    if events:
        console.print(f"\n[dim]L2 情景记忆: 共 {len(events)} 条事件 (最近 5 条)[/dim]")
        for e in events[-5:]:
            console.print(f"  [{e.timestamp[:16]}] {e.action[:60]} -> {e.result[:40]}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="llcode", description=f"LLCode v{__version__} 个人 Agent 调度中心")
    parser.add_argument("--config", default=None, help="指定配置文件路径")
    sub = parser.add_subparsers(dest="command")

    # ── init ──
    p_init = sub.add_parser("init", help="生成 config/local.yaml")
    p_init.add_argument("--path", default=None, help="输出配置路径")
    p_init.add_argument("--force", action="store_true", help="覆盖已有文件")
    p_init.add_argument("--wizard", action="store_true", help="进入交互式向导")
    p_init.set_defaults(func=cmd_init)

    # ── doctor ──
    p_doctor = sub.add_parser("doctor", help="一键体检 (Python/依赖/配置/provider/agent)")
    p_doctor.set_defaults(func=cmd_doctor)

    # ── upgrade ──
    p_upgrade = sub.add_parser("upgrade", help="升级 LLCode (仅对 install.sh 安装的环境生效)")
    p_upgrade.set_defaults(func=cmd_upgrade)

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
    p_models_remove = models_sub.add_parser("remove", help="删除一个 LLM 提供商")
    p_models_remove.add_argument("name", help="提供商名称")
    p_models_remove.set_defaults(func=cmd_models_remove)
    p_models_use = models_sub.add_parser("use", help="切换主 Agent 使用的提供商")
    p_models_use.add_argument("name", help="提供商名称")
    p_models_use.set_defaults(func=cmd_models_use)

    # ── memory ──
    p_memory = sub.add_parser("memory", help="记忆工具")
    memory_sub = p_memory.add_subparsers(dest="memory_command")
    p_recall = memory_sub.add_parser("recall", help="召回记忆")
    p_recall.add_argument("query", help="关键词")
    p_recall.add_argument("--project", default="global", help="项目名")
    p_recall.set_defaults(func=cmd_memory_recall)
    p_reindex = memory_sub.add_parser("reindex", help="给老记忆补向量 (升级到 Phase 1 向量检索)")
    p_reindex.set_defaults(func=cmd_memory_reindex)
    p_procedure = memory_sub.add_parser("procedure", help="L4 程序记忆 (可复用流程)")
    procedure_sub = p_procedure.add_subparsers(dest="procedure_command")
    p_proc_add = procedure_sub.add_parser("add", help="添加新流程")
    p_proc_add.add_argument("name", nargs="?", default=None, help="流程名称")
    p_proc_add.add_argument("--description", default=None, help="描述")
    p_proc_add.add_argument("--tags", default=None, help="标签 (逗号分隔)")
    p_proc_add.add_argument("--trigger", default=None, help="触发关键词 (逗号分隔)")
    p_proc_add.add_argument("--steps", nargs="*", default=None, help="步骤 (agent:task)")
    p_proc_add.set_defaults(func=cmd_procedure_add)
    p_proc_list = procedure_sub.add_parser("list", help="列出所有流程")
    p_proc_list.set_defaults(func=cmd_procedure_list)
    p_proc_show = procedure_sub.add_parser("show", help="显示流程详情")
    p_proc_show.add_argument("name", help="流程名称")
    p_proc_show.set_defaults(func=cmd_procedure_show)
    p_proc_run = procedure_sub.add_parser("run", help="执行流程")
    p_proc_run.add_argument("name", help="流程名称")
    p_proc_run.set_defaults(func=cmd_procedure_run)

    # ── feishu ──
    p_feishu = sub.add_parser("feishu", help="飞书接入管理")
    feishu_sub = p_feishu.add_subparsers(dest="feishu_command")
    p_fs_set = feishu_sub.add_parser("set", help="写入飞书应用凭证")
    p_fs_set.add_argument("--app-id", default=None, help="App ID")
    p_fs_set.add_argument("--app-secret", default=None, help="App Secret")
    p_fs_set.add_argument("--encrypt-key", default=None, help="Encrypt Key (选填)")
    p_fs_set.set_defaults(func=cmd_feishu_set)
    p_fs_qr = feishu_sub.add_parser("qr", help="生成扫码接入二维码 (终端)")
    p_fs_qr.add_argument("--url", default=None, help="自定义 URL (默认机器人 applink)")
    p_fs_qr.set_defaults(func=cmd_feishu_qr)
    p_fs_start = feishu_sub.add_parser("start", help="前台启动飞书长连接")
    p_fs_start.set_defaults(func=cmd_feishu_start)
    p_fs_status = feishu_sub.add_parser("status", help="查看飞书状态")
    p_fs_status.set_defaults(func=cmd_feishu_status)

    # ── chat ──
    p_chat = sub.add_parser("chat", help="进入交互式终端聊天 (主界面)")
    p_chat.add_argument("message", nargs="?", help="单次消息 (不加则进入交互模式)")
    p_chat.set_defaults(func=cmd_chat)

    # ── start ──
    p_start = sub.add_parser("start", help="启动 LLCode 守护进程 (飞书桥 + API 服务)")
    p_start.add_argument("--foreground", "-f", action="store_true", help="前台运行 (不 fork 后台进程)")
    p_start.set_defaults(func=cmd_start)

    # ── stop ──
    p_stop = sub.add_parser("stop", help="停止 LLCode 守护进程")
    p_stop.set_defaults(func=cmd_stop)

    # ── status ──
    p_status = sub.add_parser("status", help="显示 LLCode 状态")
    p_status.set_defaults(func=cmd_status)

    # ── ui ──
    p_ui = sub.add_parser("ui", help="启动本地 API 服务")
    p_ui.set_defaults(func=cmd_ui)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        banner()
        parser.print_help()
        return 0
    if args.command in ("agents", "memory", "models", "feishu") and not hasattr(args, "func"):
        parser.parse_args([args.command, "--help"])
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
