"""主 Agent — 薄调度层。对应 PLAN §4 / §7。

它本身尽量无状态: 每次对话先召回记忆 -> 理解意图 -> 决策(自答/派子agent) -> 收口 -> 写记忆。

决策通过 LLM 的 tool/function calling 实现:
- reply(text):       直接回复你 (闲聊/问答/无需动手)
- dispatch(agent, task): 把单个任务派给某个子 agent
- plan_tasks(tasks): 拆出复合任务的子任务计划(含分工+依赖), 走 DAG 执行
- remember(fact):    记一条 L3 事实
- set_project(name, brief): 切换/新建当前项目

两种分工模式 (PLAN §7.2):
- auto:   主 agent 自动决定派谁, 直接执行
- manual: 拆出计划后停下来让用户确认/调整, 再执行
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any, Callable

from openai import OpenAI
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table

from ..config import Config, LLMProvider, is_real_llm_api_key
from ..context_compress import compress_history, count_tokens
from ..memory import MemoryStore, SemanticFact
from ..memory.procedure import Procedure, ProcedureStore
from ..agents import (
    AgentInfo,
    AgentProfile,
    adapter_for,
    run_adapter,
    available_profiles,
    AgentRunResult,
)
from .dag import SubTask, TaskStatus, execute_plan
from .planner import PlanRefinement, refine_plan, suggest_fallback_agent, validate_plan_rules
from .approval import ApprovalPolicy

console = Console()
logger = logging.getLogger(__name__)


def _build_tools(agent_names: list[str]) -> list[dict[str, Any]]:
    """根据可用 agent 动态构建 TOOLS 列表。"""
    agent_enum = agent_names or ["codex", "claude", "zcode", "antigravity"]
    agent_desc = " / ".join(agent_enum)

    tools: list[dict[str, Any]] = [
        {
            "type": "function",
            "function": {
                "name": "reply",
                "description": "直接回复用户。用于闲聊、问答、或任务完成后给用户总结。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "要回复给用户的完整内容"},
                    },
                    "required": ["text"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "dispatch",
                "description": "把一个任务派给某个子 agent 执行。一次只派一个 agent 一个任务。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "agent": {
                            "type": "string",
                            "description": f"目标子 agent 名: {agent_desc}",
                            "enum": agent_enum,
                        },
                        "task": {
                            "type": "string",
                            "description": "给子 agent 的清晰、自包含的任务描述(不是给用户的,是给干活 agent 的)",
                        },
                        "reason": {
                            "type": "string",
                            "description": "为什么选这个 agent (一句话, 给用户看)",
                        },
                    },
                    "required": ["agent", "task", "reason"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "plan_tasks",
                "description": "把复合任务拆成多个子任务, 每个子任务指定 agent 和依赖关系。系统会自动优化计划(agent匹配度/依赖/粒度)再执行。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "tasks": {
                            "type": "array",
                            "description": "子任务列表",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "id": {"type": "string", "description": "唯一 id (如 t1, t2)"},
                                    "name": {"type": "string", "description": "任务名称"},
                                    "description": {"type": "string", "description": "给子 agent 的清晰任务描述"},
                                    "agent": {"type": "string", "description": f"子 agent 名: {agent_desc}", "enum": agent_enum},
                                    "depends_on": {"type": "array", "items": {"type": "string"}, "description": "前置任务 id"},
                                    "max_retries": {"type": "integer", "description": "最大重试次数(含首次, 1=不重试, 默认1)", "default": 1},
                                    "fallback_agent": {"type": "string", "description": "重试全部失败后换这个 agent (空=不换, 系统也会自动建议)", "default": ""},
                                },
                                "required": ["id", "name", "description", "agent", "depends_on"],
                            },
                        },
                        "reasoning": {
                            "type": "string",
                            "description": "为什么这样分工(给用户看)",
                        },
                    },
                    "required": ["tasks", "reasoning"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "remember",
                "description": "把一条稳定的事实或偏好写进长期记忆。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "subject": {"type": "string", "description": "主体, 如 user / 项目名"},
                        "relation": {"type": "string", "description": "关系, 如 偏好/技术栈/环境"},
                        "obj": {"type": "string", "description": "客体/值"},
                    },
                    "required": ["subject", "relation", "obj"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "set_project",
                "description": "切换或新建当前正在做的项目(更新工作记忆)。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "项目名"},
                        "brief": {"type": "string", "description": "一句话项目简介"},
                    },
                    "required": ["name", "brief"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "run_procedure",
                "description": "执行一个已保存的可复用流程(L4程序记忆)。如果你觉得用户请求匹配了某个已有流程, 就用这个执行。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "流程名称 (如 '部署 FastAPI')"},
                        "reason": {"type": "string", "description": "为什么选这个流程 (给用户看)"},
                    },
                    "required": ["name", "reason"],
                },
            },
        },
    ]
    return tools


# ── 默认 TOOLS (向后兼容) ─────────────────────────────────────
# 实际使用时应该用 MainAgent.tools (动态根据可用 agent 生成)
TOOLS = _build_tools(["codex", "claude", "zcode", "antigravity"])


SYSTEM_PROMPT_TEMPLATE = """你是 LLCode 的主 Agent — 一个调度员 + 记账员。

## 你的角色
你只跟用户对话, 自己不直接干活。真正干活的是本机的子 agent。
你的职责: ① 理解用户意图 ② 决定派谁干(或自己答) ③ 收口总结 ④ 把重要信息记进长期记忆。

## 可用的子 agent(按能力画像选人, 不要靠名字猜)
{profiles}

## 调度员硬规则(必须遵守)
1. 不碰代码的纯讨论/问答 -> 你自己用 reply 回答, 不要派 codex。
2. 需求模糊时 -> 先派 claude 或 zcode 出方案, 再派 codex 实现。绝不让 codex 在模糊需求上自由发挥。
3. 一个子任务只派一个 agent。
4. 派活时必须给出 reason (为什么选它), 让用户能纠正。
5. 子 agent 的 needs_explicit_prompt=true 时, 你给的 task 必须清晰、自包含。
6. 失败可以再试(换更明确的 task)或换 agent; 实在不行就如实告诉用户。
7. 用户表达的偏好、项目关键决策、重要事实 -> 用 remember 记下来。
8. 复合任务(多步) -> 用 plan_tasks 拆成子任务列表, 不要一次只派一个。

## 当前记忆背景
{memory}

## 工作方式
- 收到用户消息后, 先想清楚: 这是要我(reply)还是要派活(dispatch/plan_tasks)?
- 单任务 -> dispatch 直接派
- 复合任务(多步) -> plan_tasks 拆计划, 系统会按 DAG 并行/串行执行
- 派活后, 把子 agent 的产出用 reply 总结成用户能懂的话。
- 同一条消息里你可以调用多个工具(比如先 remember 再 dispatch), 但 dispatch 同一时刻只派一个。
"""


@dataclass
class TurnResult:
    """一轮对话的结果。"""
    reply_text: str = ""
    dispatched_agent: str = ""
    dispatched_task: str = ""
    agent_result: Any = None  # AgentRunResult
    facts_remembered: list[SemanticFact] = field(default_factory=list)
    project_changed: tuple[str, str] | None = None  # (name, brief)
    dag_result: Any = None  # ExecutionResult
    backend: str = ""


class MainAgent:
    """主 Agent。薄、无状态, 状态全在 MemoryStore 里。"""

    def __init__(self, config: Config, memory: MemoryStore, detected: dict[str, AgentInfo]):
        self.config = config
        self.memory = memory
        self.detected = detected
        self.profiles = available_profiles(detected)
        self.mode = config.orchestrator.default_mode  # auto / manual
        # 动态构建 tools (agent 枚举跟随可用画像)
        self.tools = _build_tools(list(self.profiles.keys()))
        # 简短对话历史 (本轮会话; 长期记忆走 MemoryStore)
        self.history: list[dict[str, Any]] = []
        self._last_user_message: str = ""  # 最近一条用户消息 (供 refine_plan 用)
        self._procedure_store: ProcedureStore | None = None  # L4 程序记忆 (懒加载)
        self.approval = ApprovalPolicy(mode=config.orchestrator.approval_mode)
        self.backend = self._select_backend()
        self.client: OpenAI | None = None
        self.model: str = ""
        if self.backend == "llm":
            provider = config.active_provider()
            assert provider is not None, "active_provider() returned None but backend is llm"
            self.model = provider.model
            self.client = OpenAI(api_key=provider.api_key, base_url=provider.base_url)
        elif not self.backend:
            raise ValueError(
                "未配置可用主 Agent。请配置 llm.api_key 或添加 LLM 提供商 (llcode models add), "
                "或安装可非交互运行的本地 codex。"
            )

    def _select_backend(self) -> str:
        requested = (self.config.orchestrator.main_backend or "auto").lower()
        has_llm = self.config.active_provider() is not None
        if requested == "llm":
            return "llm" if has_llm else ""
        if requested == "codex":
            return "codex" if self._local_main_agent_ready() else ""
        if has_llm:
            return "llm"
        return "codex" if self._local_main_agent_ready() else ""

    def _get_procedure_store(self) -> ProcedureStore:
        if self._procedure_store is None:
            self._procedure_store = ProcedureStore(self.config.memory_root_path)
        return self._procedure_store

    def _local_main_agent_ready(self) -> bool:
        name = self.config.orchestrator.main_local_agent or "codex"
        info = self.detected.get(name)
        return bool(info and info.found and info.non_interactive_ok and info.status in ("ready", "warning"))

    def _maybe_compress_history(self) -> None:
        """检查对话历史长度, 超过阈值时自动压缩。"""
        if not self.history:
            return
        threshold = self.config.memory.context_compress_threshold
        max_messages = self.config.memory.context_max_messages

        # 简单条数检查: 超过 2 倍 max_messages 时直接截断 (不浪费 token 计数)
        if len(self.history) > max_messages * 2:
            # 如果有 LLM 后端, 尝试智能压缩
            if self.backend == "llm" and self.client:
                try:
                    cr = compress_history(
                        self.history,
                        client=self.client,
                        model=self.model,
                        max_messages=max_messages,
                        threshold_tokens=threshold,
                    )
                    if cr.did_compress:
                        self.history = cr.compressed_messages
                        console.print(
                            f"[dim]上下文压缩: {cr.original_tokens} → {cr.compressed_tokens} tokens "
                            f"(节省 {cr.saved_tokens})[/dim]"
                        )
                        return
                except Exception as e:
                    logger.warning(f"上下文压缩失败, 降级为截断: {e}")

            # 兜底: 简单截断保留最近消息
            self.history = self.history[-(max_messages * 2):]

    def _system_prompt(self, user_message: str = "") -> str:
        prof_lines = []
        for name, p in self.profiles.items():
            prof_lines.append(
                f"- {name} ({p.role})\n"
                f"    擅长: {', '.join(p.best_for)}\n"
                f"    不适合: {', '.join(p.avoid_for)}"
                + ("\n    [WARN] 必须给清晰任务" if p.needs_explicit_prompt else "")
            )
        profiles_text = "\n".join(prof_lines) if prof_lines else "(暂无可用子 agent)"

        # 记忆召回: 注入工作记忆(L1) + 已知事实(L3 摘要) + 情景记忆(L2 近期事件)
        facts = self.memory._load_all_facts()[:15]  # noqa: SLF001
        facts_text = "\n".join(f"- {f.subject} {f.relation} {f.obj}" for f in facts) or "(暂无)"

        # L2 情景召回: 看用户消息相关的历史执行 (哪些 agent 成功/失败过)
        episodic_text = ""
        if user_message:
            recall = self.memory.recall(
                query=user_message,
                project=self.memory.core.current_project,
                top_k=5,
            )
            if recall.get("events"):
                ep_lines = []
                for e in recall["events"][-5:]:  # 最近 5 条相关事件
                    status = "✅" if e.success else "❌"
                    ep_lines.append(f"  - [{e.timestamp[:10]}] {status} {e.action} (agents: {','.join(e.agents)})")
                episodic_text = "近期相关执行:\n" + "\n".join(ep_lines)

        memory_text = f"{self.memory.render_core_for_prompt()}\n已知事实:\n{facts_text}"
        if episodic_text:
            memory_text += f"\n{episodic_text}"

        # L4 程序记忆: 向量匹配相关流程
        proc_text = ""
        if user_message:
            try:
                store = self._get_procedure_store()
                matched = store.search(user_message, top_k=3)
                if matched:
                    proc_lines = ["可复用流程 (匹配到已有流程, 可用 run_procedure 执行):"]
                    for p, score in matched:
                        proc_lines.append(f"  - {p.name} ({p.description[:40]}) — 匹配度 {score:.2f}, {len(p.steps)} 步")
                    proc_text = "\n".join(proc_lines)
            except Exception as e:
                logger.debug(f"L4 匹配失败: {e}")

        if proc_text:
            memory_text += f"\n{proc_text}"

        return SYSTEM_PROMPT_TEMPLATE.format(profiles=profiles_text, memory=memory_text)

    def chat(self, user_message: str, on_chunk=None) -> TurnResult:
        """处理用户一条消息, 返回这轮的结果。"""
        self._last_user_message = user_message
        result = TurnResult()
        result.backend = self.backend
        if self.backend == "codex":
            return self._chat_with_local_main_agent(user_message, result, on_chunk)

        messages = [{"role": "system", "content": self._system_prompt(user_message)}]
        # 压缩后的历史可能包含 system 角色的摘要消息, 需要合并到对话中
        for msg in self.history:
            if msg.get("role") == "system":
                # 压缩摘要: 追加到 system prompt 后面
                messages.append(msg)
            else:
                messages.append(msg)
        messages.append({"role": "user", "content": user_message})

        # 循环: LLM 可能连续调用多个工具, 直到它用 reply 收口或没工具调用
        max_iterations = 8
        for _ in range(max_iterations):
            try:
                assert self.client is not None
                resp = self.client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    tools=self.tools,
                    tool_choice="auto",
                    temperature=0.3,
                )
            except Exception as e:
                result.reply_text = f"(调用 LLM 失败: {e})"
                return result

            msg = resp.choices[0].message
            messages.append(msg.model_dump(exclude_none=True))

            # 没有工具调用 -> 用正文收口
            if not msg.tool_calls:
                if msg.content:
                    result.reply_text = msg.content
                break

            # 处理每个工具调用
            for call in msg.tool_calls:
                fn = call.function.name
                try:
                    args = json.loads(call.function.arguments or "{}")
                except Exception:
                    args = {}

                tool_output = self._handle_tool(fn, args, result, on_chunk)

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "name": fn,
                        "content": str(tool_output)[:4000],
                    }
                )

            # 如果这轮有 dispatch, 子 agent 已执行完, 让 LLM 再走一轮做总结(reply)
            if result.dispatched_agent and not result.reply_text:
                continue
            # 没有 dispatch 且没有更多工具调用 -> 结束
            if not msg.tool_calls:
                break

        # 没收到任何 reply 内容时, 兜底
        if not result.reply_text and result.agent_result:
            result.reply_text = result.agent_result.to_llm_text()

        # 写记忆(L2 情景): 这一轮发生了什么
        self.memory.add_episodic(
            project=self.memory.core.current_project,
            user_message=user_message,
            agents=([result.dispatched_agent] if result.dispatched_agent else ["self"]),
            action=result.dispatched_task or "(直接回复)",
            result=result.reply_text[:300],
            success=bool(result.reply_text),
        )
        self.history.append({"role": "user", "content": user_message})
        self.history.append({"role": "assistant", "content": result.reply_text})
        # 上下文压缩: 超过阈值时自动压缩历史
        self._maybe_compress_history()

        return result

    def _chat_with_local_main_agent(self, user_message: str, result: TurnResult, on_chunk=None) -> TurnResult:
        """Use local codex as a read-only main-agent reply backend."""
        memory_text = self.memory.render_recall_for_prompt(
            user_message,
            self.memory.core.current_project,
            self.config.memory.recall_top_k,
        )
        prompt = (
            "你是 LLCode 的主 Agent，正在通过飞书或本地 UI 和用户对话。\n"
            "请直接回复用户，不要修改文件，不要执行命令，不要要求用户再去配置 LLM API key。\n"
            "如果用户提出开发任务，先给出清晰的下一步建议；如果只是聊天或问状态，就简洁回答。\n\n"
            f"当前项目: {self.memory.core.current_project}\n"
            f"记忆召回:\n{memory_text}\n\n"
            f"用户消息:\n{user_message}"
        )
        adapter = self._configured_adapter_for(self.config.orchestrator.main_local_agent or "codex", read_only=True)
        run = run_adapter(adapter, prompt, on_chunk=on_chunk)
        result.dispatched_agent = adapter.name
        result.dispatched_task = "main-agent local reply"
        result.agent_result = run
        result.reply_text = run.summary or run.output.strip()
        if not run.success:
            result.reply_text = (
                "LLCode 收到消息了，但本地 Codex 主 Agent 调用失败。"
                f"{(' 错误: ' + run.error) if run.error else ''}"
            )
        self.memory.add_episodic(
            project=self.memory.core.current_project,
            user_message=user_message,
            agents=[adapter.name],
            action=result.dispatched_task,
            result=result.reply_text[:300],
            success=run.success,
        )
        self.history.append({"role": "user", "content": user_message})
        self.history.append({"role": "assistant", "content": result.reply_text})
        self._maybe_compress_history()
        return result

    def _handle_tool(self, fn: str, args: dict, result: TurnResult, on_chunk=None) -> str:
        """执行单个工具调用, 返回给 LLM 的结果文本。"""
        if fn == "reply":
            result.reply_text = args.get("text", "")
            console.print(Panel(result.reply_text, title="[bold green]主 Agent 回复[/]", border_style="green"))
            return "已回复用户"

        if fn == "dispatch":
            agent = args.get("agent", "")
            task = args.get("task", "")
            reason = args.get("reason", "")
            if agent not in self.profiles:
                return f"错误: {agent} 不可用或未检测到"
            console.print(f"[cyan]分工决策:[/cyan] {agent} ← {reason}")
            console.print(f"[dim]任务: {task}[/dim]")
            r = self._run_configured_agent(agent, task, on_chunk)
            result.dispatched_agent = agent
            result.dispatched_task = task
            result.agent_result = r
            console.print(r.to_llm_text())
            return r.to_llm_text()

        if fn == "plan_tasks":
            return self._handle_plan_tasks(args, result, on_chunk)

        if fn == "remember":
            fact = SemanticFact(
                subject=args.get("subject", "user"),
                relation=args.get("relation", ""),
                obj=args.get("obj", ""),
            )
            self.memory.add_fact(fact)
            result.facts_remembered.append(fact)
            console.print(f"[magenta]记忆已存:[/magenta] {fact.subject} {fact.relation} {fact.obj}")
            return "已记住"

        if fn == "set_project":
            name = args.get("name", "global")
            brief = args.get("brief", "")
            self.memory.core.current_project = name
            self.memory.core.project_brief = brief
            self.memory.save_core()
            result.project_changed = (name, brief)
            console.print(f"[blue]项目切换:[/blue] {name} — {brief}")
            return f"当前项目设为 {name}"

        if fn == "run_procedure":
            return self._handle_run_procedure(args, result, on_chunk)

        return "未知工具"

    def _handle_plan_tasks(self, args: dict, result: TurnResult, on_chunk=None) -> str:
        """处理 plan_tasks: 拆计划 -> [自动优化] -> (手动确认) -> DAG 执行。"""
        raw_tasks = args.get("tasks", [])
        reasoning = args.get("reasoning", "")

        # 保存原始用户请求 (从 result 或上下文获取)
        user_request = self._last_user_message or reasoning

        # ── 两阶段规划: Draft → Refine ──
        refined_tasks = raw_tasks
        refinement_info = ""
        planning_mode = self.config.orchestrator.planning_mode
        if planning_mode == "refine" and self.backend == "llm" and self.client and raw_tasks:
            console.print("[dim cyan]正在优化任务计划...[/dim cyan]")
            try:
                # 构造记忆上下文给 refine
                mem_context = self.memory.render_recall_for_prompt(
                    user_request,
                    self.memory.core.current_project,
                    top_k=5,
                )
                refinement = refine_plan(
                    draft_tasks=raw_tasks,
                    user_request=user_request,
                    profiles=self.profiles,
                    memory_context=mem_context,
                    client=self.client,
                    model=self.model,
                )

                if refinement.was_refined and refinement.refined_tasks:
                    refined_tasks = refinement.refined_tasks
                    refinement_info = "\n".join(f"  - {c}" for c in refinement.changes) if refinement.changes else "  - (结构已优化)"
                    console.print(Panel(
                        f"[green]计划已优化:[/green]\n{refinement_info}",
                        title="[bold]计划优化[/]",
                        border_style="green",
                    ))
                elif refinement.error:
                    logger.warning(f"计划优化失败: {refinement.error}")
                    # 降级: 用规则检查
                    issues = validate_plan_rules(raw_tasks, self.profiles)
                    if issues:
                        refinement_info = "\n".join(f"  - {i}" for i in issues)
                        console.print(f"[yellow]规则检查发现 {len(issues)} 个问题:[/yellow]\n{refinement_info}")
            except Exception as e:
                logger.warning(f"计划优化异常: {e}")

        # 转成 SubTask
        tasks: list[SubTask] = []
        for t in refined_tasks:
            # 自动补 fallback_agent (如果没设且 agent 有同类备选)
            fallback = t.get("fallback_agent", "")
            if not fallback and t.get("agent"):
                suggested = suggest_fallback_agent(t["agent"], self.profiles)
                if suggested:
                    fallback = suggested

            tasks.append(SubTask(
                id=t["id"],
                name=t["name"],
                description=t["description"],
                agent=t["agent"],
                depends_on=t.get("depends_on", []),
                max_retries=t.get("max_retries", 1),
                fallback_agent=fallback,
            ))

        # 过滤掉不可用的 agent
        before = len(tasks)
        tasks = [t for t in tasks if t.agent in self.profiles]
        dropped = before - len(tasks)
        if dropped:
            console.print(f"[yellow]⚠ 已跳过 {dropped} 个不可用 agent 的子任务[/yellow]")
        if not tasks:
            return "错误: 所有子任务指定的 agent 都不可用"

        # 显示计划
        console.print(f"\n[cyan]分工理由:[/cyan] {reasoning}")
        self._show_plan(tasks)

        # 手动模式 -> 让用户确认
        if self.mode == "manual":
            confirmed = self._confirm_plan(tasks)
            if not confirmed:
                return "用户取消了计划执行"

        # DAG 执行
        dag_result = execute_plan(
            tasks,
            lambda a, t, c: self._run_configured_agent(a, f"{t}\n\n上游上下文:\n{c}" if c else t, on_chunk),
            max_concurrency=self.config.orchestrator.max_concurrency,
        )
        result.dag_result = dag_result
        return dag_result.all_outputs_text()

    def _handle_run_procedure(self, args: dict, result: TurnResult, on_chunk=None) -> str:
        """执行一个已保存的流程。"""
        name = args.get("name", "")
        reason = args.get("reason", "")

        store = self._get_procedure_store()
        proc = store.get(name)
        if not proc:
            return f"错误: 流程 '{name}' 不存在。可用流程: {', '.join(p.name for p in store.list_all())}"

        console.print(f"\n[cyan]执行流程:[/cyan] {proc.name} ← {reason}")
        console.print(f"[dim]{proc.description} ({len(proc.steps)} 步)[/dim]")

        subtasks = store.to_subtasks(proc)
        result.dispatched_task = f"procedure:{proc.name}"
        result.dispatched_agent = ",".join(s.agent for s in proc.steps)

        dag_result = execute_plan(
            subtasks,
            lambda a, t, c: self._run_configured_agent(a, f"{t}\n\n上游上下文:\n{c}" if c else t, on_chunk),
            max_concurrency=self.config.orchestrator.max_concurrency,
        )
        result.dag_result = dag_result

        if dag_result.success:
            store.increment_usage(name)
            console.print(f"[green]✓ 流程 '{proc.name}' 完成 ({dag_result.duration:.1f}s)[/green]")
        else:
            console.print(f"[red]✗ 流程 '{proc.name}' 失败 ({dag_result.duration:.1f}s)[/red]")

        return dag_result.all_outputs_text()

    def _show_plan(self, tasks: list[SubTask]) -> None:
        """在终端显示任务计划表。"""
        table = Table(title="任务分配计划", show_header=True, header_style="bold cyan")
        table.add_column("ID", style="dim")
        table.add_column("任务", style="white")
        table.add_column("Agent", style="green")
        table.add_column("依赖", style="yellow")
        table.add_column("重试", style="magenta")
        table.add_column("备选", style="dim")

        for t in tasks:
            deps = ",".join(t.depends_on) if t.depends_on else "无"
            retry_str = str(t.max_retries) if t.max_retries > 1 else "-"
            fallback = t.fallback_agent or "-"
            table.add_row(t.id, t.name, t.agent, deps, retry_str, fallback)
        console.print(table)

    def _confirm_plan(self, tasks: list[SubTask]) -> bool:
        """手动模式下让用户确认/调整计划。返回是否继续执行。"""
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

        # 编辑模式
        if inp.startswith("edit"):
            return self._edit_plan(tasks, inp)

        return True

    def _edit_plan(self, tasks: list[SubTask], inp: str) -> bool:
        """编辑计划中的某个任务分配。"""
        parts = inp.split(maxsplit=2)
        if len(parts) < 3:
            console.print("[yellow]格式: edit [任务号] [新agent][/yellow]")
            return self._confirm_plan(tasks)  # 重新确认
        try:
            idx = int(parts[1]) - 1
            new_agent = parts[2]
            if not (0 <= idx < len(tasks)):
                console.print("[yellow]无效的任务号[/yellow]")
                return self._confirm_plan(tasks)
            if new_agent not in self.profiles:
                console.print(f"[yellow]agent {new_agent} 不可用[/yellow]")
                return self._confirm_plan(tasks)
            tasks[idx].agent = new_agent
            console.print(f"[green]已更新: 任务 {idx+1} -> {new_agent}[/green]")
            return self._confirm_plan(tasks)  # 重新确认
        except (ValueError, IndexError):
            console.print("[yellow]无效的编辑格式[/yellow]")
            return self._confirm_plan(tasks)

    def _agent_timeout(self, agent: str) -> int:
        ac = self.config.agents.get(agent)
        if ac:
            return ac.timeout
        return 300

    def _configured_adapter_for(self, agent: str, *, read_only: bool = False):
        ac = self.config.agents.get(agent)
        command = ac.command if ac and ac.command else None
        if read_only and agent == "codex":
            command = (
                "codex exec -c approval_policy=\"never\" --skip-git-repo-check "
                "--sandbox read-only --json --output-last-message {outfile} {prompt}"
            )
        if ac:
            return adapter_for(
                agent,
                command_template=command,
                cwd=ac.cwd or None,
                timeout=ac.timeout,
                env=ac.env,
            )
        return adapter_for(agent, command_template=command, timeout=self._agent_timeout(agent))

    def _run_configured_agent(self, agent: str, task: str, on_chunk=None) -> AgentRunResult:
        # 权限审批
        if self.approval.needs_approval(agent, task):
            decision = self.approval.prompt_approval(agent, task)
            if decision.action == "deny":
                console.print(f"[red]✗ 用户拒绝: {agent} ← {task[:80]}[/red]")
                return AgentRunResult(
                    agent=agent,
                    success=False,
                    summary="",
                    error=f"用户拒绝执行: {decision.reason}",
                )
        adapter = self._configured_adapter_for(agent)
        return run_adapter(adapter, task, on_chunk=on_chunk)
