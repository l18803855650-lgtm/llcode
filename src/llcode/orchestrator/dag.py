"""子任务定义 + DAG 编排 — 对应 PLAN §7。

支持三种形态:
- 单任务: 派一个 agent
- 并行: 多个无依赖子任务同时跑
- 串行: 上游产出喂给下游 (依赖链)

用依赖图(DAG)统一表达: 无依赖 -> 同层并行; 有依赖 -> 跨层串行。
天然支持"纯并行/纯串行/混合"。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

from rich.console import Console

from ..agents import AgentRunResult

console = Console()


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"  # 因依赖失败而跳过


@dataclass
class SubTask:
    id: str
    name: str
    description: str  # 给干活 agent 的清晰任务
    agent: str  # 目标子 agent 名
    depends_on: list[str] = field(default_factory=list)  # 前置任务 id
    status: TaskStatus = TaskStatus.PENDING
    result: AgentRunResult | None = None  # 执行产出
    error: str = ""
    start_time: float = 0.0
    end_time: float = 0.0
    # v0.3: 重试 + 换 Agent
    max_retries: int = 1  # 最大重试次数 (含首次, 1=不重试)
    fallback_agent: str = ""  # 重试全部失败后换这个 agent (空=不换)
    retry_count: int = 0  # 已重试次数
    tried_agents: list[str] = field(default_factory=list)  # 已尝试的 agent 列表

    @property
    def elapsed(self) -> float:
        if self.start_time and self.end_time:
            return self.end_time - self.start_time
        return 0.0

    def to_summary_line(self) -> str:
        icon = {
            TaskStatus.COMPLETED: "[green][OK][/green]",
            TaskStatus.FAILED: "[red][FAIL][/red]",
            TaskStatus.SKIPPED: "[yellow][SKIP][/yellow]",
            TaskStatus.RUNNING: "[blue][RUN][/blue]",
            TaskStatus.PENDING: "[dim][-][/dim]",
        }.get(self.status, "?")
        deps = f" (<- {','.join(self.depends_on)})" if self.depends_on else ""
        return f"  {icon} agent={self.agent} {self.name}{deps}"


@dataclass
class ExecutionResult:
    success: bool
    tasks: list[SubTask]
    duration: float
    summary: str

    def all_outputs_text(self) -> str:
        """把所有子任务的产出拼成文本(供主 agent 收口总结)。"""
        parts = []
        for t in self.tasks:
            if t.result:
                parts.append(t.result.to_llm_text())
        return "\n\n".join(parts) if parts else "(无产出)"


# 事件回调类型: (event_type, subtask) — 用于实时面板 §8
EventListener = Callable[[str, SubTask], None]


def _detect_cycle(tasks: list[SubTask]) -> str | None:
    """DFS 检测环, 返回环节点 id 或 None。"""
    by_id = {t.id: t for t in tasks}
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {t.id: WHITE for t in tasks}

    def dfs(tid: str) -> str | None:
        color[tid] = GRAY
        for dep in by_id[tid].depends_on:
            if dep not in by_id:
                continue
            if color[dep] == GRAY:
                return dep
            if color[dep] == WHITE:
                found = dfs(dep)
                if found:
                    return found
        color[tid] = BLACK
        return None

    for t in tasks:
        if color[t.id] == WHITE:
            cyc = dfs(t.id)
            if cyc:
                return cyc
    return None


def _execution_layers(tasks: list[SubTask]) -> list[list[SubTask]]:
    """拓扑分层: 同层无依赖可并行。"""
    by_id = {t.id: t for t in tasks}
    in_degree: dict[str, int] = {t.id: len(t.depends_on) for t in tasks}
    dependents: dict[str, list[str]] = {t.id: [] for t in tasks}
    for t in tasks:
        for dep in t.depends_on:
            if dep in dependents:
                dependents[dep].append(t.id)

    layers: list[list[SubTask]] = []
    remaining = dict(in_degree)
    while remaining:
        layer_ids = [tid for tid, d in remaining.items() if d == 0]
        if not layer_ids:
            raise ValueError("检测到循环依赖, 无法分层执行")
        layer = [by_id[tid] for tid in layer_ids]
        layers.append(layer)
        for tid in layer_ids:
            del remaining[tid]
            for child in dependents[tid]:
                if child in remaining:
                    remaining[child] -= 1
    return layers


def execute_plan(
    tasks: list[SubTask],
    runner: Callable[[str, str, str | None], AgentRunResult],
    *,
    max_concurrency: int = 3,
    on_event: EventListener | None = None,
) -> ExecutionResult:
    """按 DAG 执行子任务计划。

    runner(agent, task_desc, context) -> AgentRunResult
      由调用方提供, 内部调 llcode.agents.run_agent 并把上游摘要当 context 传入。
    context: 上游依赖任务的产出摘要 (子 agent 通讯, PLAN §7.4)。
    on_event: 可选事件回调 (started/completed/failed/skipped/retrying/fallback), 用于实时面板。

    v0.3: 支持失败重试 + 换 Agent:
      - 失败后自动重试 (max_retries 次)
      - 重试仍失败且有 fallback_agent → 换 agent 再试一次
    """
    if _detect_cycle(tasks):
        raise ValueError("子任务存在循环依赖")
    layers = _execution_layers(tasks)
    by_id = {t.id: t for t in tasks}

    console.print(f"\n[bold cyan]执行计划:[/bold cyan] {len(layers)} 层, {len(tasks)} 个子任务")
    for i, layer in enumerate(layers, 1):
        console.print(
            f"  [dim]第 {i} 层 (并行 {len(layer)}):[/dim] "
            + ", ".join(f"[{t.agent}]{t.name}" for t in layer)
        )
    console.print()

    start = time.time()
    completed: set[str] = set()
    failed: set[str] = set()
    import concurrent.futures

    for layer_idx, layer in enumerate(layers, 1):
        console.print(f"[cyan][RUN] 第 {layer_idx}/{len(layers)} 层 ({len(layer)} 并行)[/cyan]")
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_concurrency) as pool:
            futures = {
                pool.submit(_run_one, t, by_id, runner, completed, failed, on_event): t
                for t in layer
            }
            for fut in concurrent.futures.as_completed(futures):
                t = futures[fut]
                try:
                    fut.result()
                except Exception as e:  # noqa: BLE001
                    t.status = TaskStatus.FAILED
                    t.error = f"执行异常: {e}"
                    failed.add(t.id)
                # 汇总本任务结局
                if t.status == TaskStatus.COMPLETED:
                    completed.add(t.id)
                elif t.status == TaskStatus.FAILED:
                    failed.add(t.id)

    duration = time.time() - start
    ok = sum(1 for t in tasks if t.status == TaskStatus.COMPLETED)
    bad = sum(1 for t in tasks if t.status == TaskStatus.FAILED)
    skip = sum(1 for t in tasks if t.status == TaskStatus.SKIPPED)
    summary = f"完成 {ok} | 失败 {bad} | 跳过 {skip} | 耗时 {duration:.1f}s"
    console.print(f"\n[bold]结果:[/bold] {summary}")
    for t in tasks:
        console.print(t.to_summary_line())

    return ExecutionResult(success=bad == 0, tasks=tasks, duration=duration, summary=summary)


def _run_one(
    task: SubTask,
    by_id: dict[str, SubTask],
    runner: Callable[[str, str, str | None], AgentRunResult],
    completed: set[str],
    failed: set[str],
    on_event: EventListener | None,
) -> None:
    """执行单个子任务 (含依赖失败跳过 + 上游摘要注入 + 重试 + 换 Agent)。

    v0.3 重试逻辑:
    1. 首次失败 → 如果 retry_count < max_retries-1 → 重试同一 agent
    2. 重试仍失败且有 fallback_agent → 换 agent 再试
    3. 都失败 → 标记 FAILED
    """
    # 依赖失败 -> 跳过
    failed_dep = next((d for d in task.depends_on if d in failed), None)
    if failed_dep:
        task.status = TaskStatus.SKIPPED
        task.error = f"因依赖 {failed_dep} 失败而跳过"
        if on_event:
            on_event("skipped", task)
        console.print(f"  [yellow][SKIP] agent={task.agent} {task.name} - 跳过(依赖失败)[/yellow]")
        return

    # 构造上游通讯上下文 (PLAN §7.4: 主 agent 中转摘要)
    context_parts = []
    for dep_id in task.depends_on:
        dep = by_id.get(dep_id)
        if dep and dep.result and dep.result.success:
            context_parts.append(f"[上游 {dep.name} 的产出]\n{dep.result.summary[:600]}")
    context = "\n\n".join(context_parts) if context_parts else None

    # 当前 agent (可能被换掉)
    current_agent = task.agent
    task.tried_agents.append(current_agent)
    max_attempts = task.max_retries + (1 if task.fallback_agent else 0)

    for attempt in range(max_attempts):
        task.status = TaskStatus.RUNNING
        task.start_time = time.time()
        if on_event:
            on_event("started", task)

        if attempt == 0:
            console.print(f"  [blue][RUN] agent={current_agent} {task.name}...[/blue]")
        else:
            console.print(f"  [blue][RETRY {attempt}] agent={current_agent} {task.name}...[/blue]")

        try:
            result = runner(current_agent, task.description, context)
            task.result = result
            if result.success:
                task.status = TaskStatus.COMPLETED
                task.agent = current_agent  # 记录最终成功的 agent
                task.end_time = time.time()
                if on_event:
                    on_event("completed", task)
                console.print(f"  [green][OK] agent={current_agent} {task.name} - 完成 ({task.elapsed:.1f}s)[/green]")
                return
            else:
                task.error = result.error or "未返回有效内容"
                task.end_time = time.time()
        except Exception as e:  # noqa: BLE001
            task.error = f"执行异常: {e}"
            task.end_time = time.time()

        # 失败处理
        task.retry_count = attempt + 1
        if on_event:
            on_event("failed", task)

        # 还能重试同一 agent?
        if attempt < task.max_retries - 1:
            console.print(f"  [yellow][RETRY] agent={current_agent} {task.name} - 失败, 将重试 ({attempt+1}/{task.max_retries-1})[/yellow]")
            if on_event:
                on_event("retrying", task)
            continue

        # 同一 agent 重试耗尽, 尝试 fallback_agent
        if task.fallback_agent and task.fallback_agent not in task.tried_agents:
            console.print(f"  [magenta][FALLBACK] {current_agent} → {task.fallback_agent} {task.name}[/magenta]")
            if on_event:
                on_event("fallback", task)
            current_agent = task.fallback_agent
            task.tried_agents.append(current_agent)
            continue

        # 所有尝试都失败
        break

    # 最终失败
    task.status = TaskStatus.FAILED
    console.print(f"  [red][FAIL] agent={current_agent} {task.name} - 失败: {task.error[:80]}[/red]")
    if on_event:
        on_event("failed", task)
