"""Plan refinement, confirmation, and DAG execution for the main agent."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Callable

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table

from .dag import SubTask, execute_plan
from .planner import refine_plan, suggest_fallback_agent, validate_plan_rules
from .post_execution import learn_from_dag

if TYPE_CHECKING:
    from ..agents import AgentRunResult
    from .main_agent import MainAgent, TurnResult

logger = logging.getLogger(__name__)
console = Console()


class PlanRunner:
    """Encapsulates plan_tasks and run_procedure tool flows."""

    def __init__(self, agent: MainAgent) -> None:
        self._agent = agent

    def execute_plan_tasks(
        self,
        args: dict,
        result: TurnResult,
        on_chunk: Callable[..., Any] | None = None,
        event_sink: Any | None = None,
    ) -> str:
        raw_tasks = args.get("tasks", [])
        reasoning = args.get("reasoning", "")
        user_request = self._agent._last_user_message or reasoning  # noqa: SLF001

        refined_tasks = raw_tasks
        planning_mode = self._agent.config.orchestrator.planning_mode
        if (
            planning_mode == "refine"
            and self._agent.backend == "llm"
            and self._agent.client
            and raw_tasks
        ):
            console.print("[dim cyan]正在优化任务计划...[/dim cyan]")
            try:
                mem_context = self._agent.memory.render_recall_for_prompt(
                    user_request,
                    self._agent.memory.core.current_project,
                    top_k=5,
                )
                refinement = refine_plan(
                    draft_tasks=raw_tasks,
                    user_request=user_request,
                    profiles=self._agent.profiles,
                    memory_context=mem_context,
                    client=self._agent.client,
                    model=self._agent.model,
                )
                if refinement.was_refined and refinement.refined_tasks:
                    refined_tasks = refinement.refined_tasks
                    refinement_info = (
                        "\n".join(f"  - {c}" for c in refinement.changes)
                        if refinement.changes
                        else "  - (结构已优化)"
                    )
                    console.print(
                        Panel(
                            f"[green]计划已优化:[/green]\n{refinement_info}",
                            title="[bold]计划优化[/]",
                            border_style="green",
                        )
                    )
                elif refinement.error:
                    logger.warning("计划优化失败: %s", refinement.error)
                    issues = validate_plan_rules(raw_tasks, self._agent.profiles)
                    if issues:
                        refinement_info = "\n".join(f"  - {i}" for i in issues)
                        console.print(
                            f"[yellow]规则检查发现 {len(issues)} 个问题:[/yellow]\n{refinement_info}"
                        )
            except Exception as e:  # noqa: BLE001
                logger.warning("计划优化异常: %s", e)

        tasks = self._build_subtasks(refined_tasks)
        before = len(tasks)
        tasks = [t for t in tasks if t.agent in self._agent.profiles]
        dropped = before - len(tasks)
        if dropped:
            console.print(f"[yellow]⚠ 已跳过 {dropped} 个不可用 agent 的子任务[/yellow]")
        if not tasks:
            return "错误: 所有子任务指定的 agent 都不可用"

        console.print(f"\n[cyan]分工理由:[/cyan] {reasoning}")
        self._show_plan(tasks)
        if event_sink is not None:
            try:
                event_sink.set_tasks(tasks)
            except Exception:  # noqa: BLE001
                logger.debug("execution event sink failed to snapshot tasks")

        if self._agent.mode == "manual":
            if not self._confirm_plan(tasks):
                return "用户取消了计划执行"

        dag_result = execute_plan(
            tasks,
            lambda a, t, c: self._agent._run_configured_agent(  # noqa: SLF001
                a,
                f"{t}\n\n上游上下文:\n{c}" if c else t,
                on_chunk,
            ),
            max_concurrency=self._agent.config.orchestrator.max_concurrency,
            on_event=event_sink.on_event if event_sink is not None else None,
        )
        result.dag_result = dag_result
        suffix = learn_from_dag(self._agent, dag_result)
        return dag_result.all_outputs_text() + suffix

    def execute_procedure(
        self,
        args: dict,
        result: TurnResult,
        on_chunk: Callable[..., Any] | None = None,
        event_sink: Any | None = None,
    ) -> str:
        name = args.get("name", "")
        reason = args.get("reason", "")

        store = self._agent._get_procedure_store()  # noqa: SLF001
        proc = store.get(name)
        if not proc:
            available = ", ".join(p.name for p in store.list_all())
            return f"错误: 流程 '{name}' 不存在。可用流程: {available}"

        console.print(f"\n[cyan]执行流程:[/cyan] {proc.name} ← {reason}")
        console.print(f"[dim]{proc.description} ({len(proc.steps)} 步)[/dim]")

        subtasks = store.to_subtasks(proc)
        if event_sink is not None:
            try:
                event_sink.set_tasks(subtasks)
            except Exception:  # noqa: BLE001
                logger.debug("execution event sink failed to snapshot procedure tasks")
        result.dispatched_task = f"procedure:{proc.name}"
        result.dispatched_agent = ",".join(s.agent for s in proc.steps)

        dag_result = execute_plan(
            subtasks,
            lambda a, t, c: self._agent._run_configured_agent(  # noqa: SLF001
                a,
                f"{t}\n\n上游上下文:\n{c}" if c else t,
                on_chunk,
            ),
            max_concurrency=self._agent.config.orchestrator.max_concurrency,
            on_event=event_sink.on_event if event_sink is not None else None,
        )
        result.dag_result = dag_result

        if dag_result.success:
            store.increment_usage(name)
            console.print(
                f"[green]✓ 流程 '{proc.name}' 完成 ({dag_result.duration:.1f}s)[/green]"
            )
        else:
            console.print(
                f"[red]✗ 流程 '{proc.name}' 失败 ({dag_result.duration:.1f}s)[/red]"
            )

        suffix = learn_from_dag(self._agent, dag_result) if dag_result.success else ""
        return dag_result.all_outputs_text() + suffix

    def _build_subtasks(self, refined_tasks: list[dict]) -> list[SubTask]:
        tasks: list[SubTask] = []
        for item in refined_tasks:
            fallback = item.get("fallback_agent", "")
            if not fallback and item.get("agent"):
                suggested = suggest_fallback_agent(item["agent"], self._agent.profiles)
                if suggested:
                    fallback = suggested
            tasks.append(
                SubTask(
                    id=item["id"],
                    name=item["name"],
                    description=item["description"],
                    agent=item["agent"],
                    depends_on=item.get("depends_on", []),
                    max_retries=item.get("max_retries", 1),
                    fallback_agent=fallback,
                )
            )
        return tasks

    def _show_plan(self, tasks: list[SubTask]) -> None:
        table = Table(title="任务分配计划", show_header=True, header_style="bold cyan")
        table.add_column("ID", style="dim")
        table.add_column("任务", style="white")
        table.add_column("Agent", style="green")
        table.add_column("依赖", style="yellow")
        table.add_column("重试", style="magenta")
        table.add_column("备选", style="dim")

        for task in tasks:
            deps = ",".join(task.depends_on) if task.depends_on else "无"
            retry_str = str(task.max_retries) if task.max_retries > 1 else "-"
            table.add_row(
                task.id,
                task.name,
                task.agent,
                deps,
                retry_str,
                task.fallback_agent or "-",
            )
        console.print(table)

    def _confirm_plan(self, tasks: list[SubTask]) -> bool:
        console.print("\n[yellow]手动模式: 请确认任务分配。输入:[/yellow]")
        console.print("  [green]y[/green] 或回车 -> 确认执行")
        console.print("  [red]n[/red] -> 取消")
        console.print("  [dim]edit [任务号] [新agent] -> 修改某个任务的 agent[/dim]")
        try:
            inp = Prompt.ask("[bold]确认?[/bold]", default="y").strip().lower()
        except (EOFError, KeyboardInterrupt):
            inp = "y"

        if inp == "n":
            console.print("[yellow]已取消[/yellow]")
            return False
        if inp.startswith("edit"):
            return self._edit_plan(tasks, inp)
        return True

    def _edit_plan(self, tasks: list[SubTask], inp: str) -> bool:
        parts = inp.split(maxsplit=2)
        if len(parts) < 3:
            console.print("[yellow]格式: edit [任务号] [新agent][/yellow]")
            return self._confirm_plan(tasks)
        try:
            idx = int(parts[1]) - 1
            new_agent = parts[2]
            if not (0 <= idx < len(tasks)):
                console.print("[yellow]无效的任务号[/yellow]")
                return self._confirm_plan(tasks)
            if new_agent not in self._agent.profiles:
                console.print(f"[yellow]agent {new_agent} 不可用[/yellow]")
                return self._confirm_plan(tasks)
            tasks[idx].agent = new_agent
            console.print(f"[green]已更新: 任务 {idx + 1} -> {new_agent}[/green]")
            return self._confirm_plan(tasks)
        except (ValueError, IndexError):
            console.print("[yellow]无效的编辑格式[/yellow]")
            return self._confirm_plan(tasks)
