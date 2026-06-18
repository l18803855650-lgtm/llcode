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
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from openai import OpenAI
from rich.console import Console
from rich.panel import Panel

from ..config import Config, LLMProvider, is_real_llm_api_key
from ..context_compress import compress_history, count_tokens
from ..memory import MemoryStore, SemanticFact
from ..memory.procedure import Procedure, ProcedureStore
from ..session import SessionStore, Conversation
from ..agents import (
    AgentInfo,
    AgentProfile,
    adapter_for,
    run_adapter,
    available_profiles,
    apply_custom_agents,
    AgentRunResult,
)
from .approval import ApprovalPolicy
from .runlog import log_agent_call
from .tools import build_tool_schemas, handle_tool_call
from .builtin_tools import BuiltinToolContext, BuiltinToolExecutor
from .plan_runner import PlanRunner

console = Console()
logger = logging.getLogger(__name__)


def _build_tools(agent_names: list[str]) -> list[dict[str, Any]]:
    """根据可用 agent 动态构建 TOOLS 列表 (委托给 tools.build_tool_schemas)。"""
    return build_tool_schemas(agent_names)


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

## 你自己的工具 (简单任务自己干, 别动不动就派子 agent)
- run_command: 直接在本机跑命令(运行代码、截图、看系统、装包、git 等)。
- read_file / write_file / list_dir: 直接读写本机文件、看目录。
- 简单代码/脚本你可以自己 write_file 再 run_command 运行, 不需要 codex。
- 只有"大型/多步/需要深度改代码库"的任务才 dispatch 给 codex; 模糊需求先派 claude 出方案。

## 工作方式
- 收到用户消息后, 先想清楚: 自己用工具就能搞定吗? 能就自己干(run_command/read_file/write_file)。
- 需要专业编码能力的复杂任务 -> dispatch 给 codex; 复合多步 -> plan_tasks 拆 DAG。
- 干完后, 用 reply 把结果总结成用户能懂的话。
- 同一条消息里可以连续调用多个工具(先 read_file 看, 再 write_file 写, 再 run_command 跑)。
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
    reasoning: str = ""  # 模型思考过程 (若提供 reasoning_content)


class MainAgent:
    """主 Agent。薄、无状态, 状态全在 MemoryStore 里。"""

    def __init__(self, config: Config, memory: MemoryStore, detected: dict[str, AgentInfo],
                 session_store: SessionStore | None = None):
        self.config = config
        self.memory = memory
        # 会话持久化 (可选; 传 None 则不落盘)
        self.session_store = session_store
        self._conversation: Conversation | None = None
        # 合并配置里的自定义 agent (开源用户可登记本机任意 CLI agent)
        self.detected = apply_custom_agents(dict(detected), config.agents)
        self.profiles = available_profiles(self.detected)
        self.mode = config.orchestrator.default_mode  # auto / manual
        # 动态构建 tools (agent 枚举跟随可用画像)
        self.tools = _build_tools(list(self.profiles.keys()))
        # 简短对话历史 (本轮会话; 长期记忆走 MemoryStore)
        self.history: list[dict[str, Any]] = []
        self._last_user_message: str = ""  # 最近一条用户消息 (供 refine_plan 用)
        self._procedure_store: ProcedureStore | None = None  # L4 程序记忆 (懒加载)
        self.approval = ApprovalPolicy(mode=config.orchestrator.approval_mode)
        # v0.6: 思考强度 / Plan 模式 / 打断
        self.reasoning_effort: str = config.orchestrator.reasoning_effort or ""
        self._plan_mode: bool = False
        self.cancel_event = threading.Event()
        self._last_prompt_tokens: int = 0  # 最近一次 LLM 调用的真实上下文 token 数
        # 会话标识 (新会话时重置, 用于记忆按会话归档)
        import uuid
        self.session_id: str = uuid.uuid4().hex[:12]
        self.client: OpenAI | None = None
        self.model: str = ""
        self._provider_name: str = ""
        self._plan_runner = PlanRunner(self)
        self.backend = self._select_backend()
        self._init_client()

    def _init_client(self) -> None:
        """根据当前 config 初始化 LLM client / 后端 (不动对话历史)。"""
        self.backend = self._select_backend()
        self.client = None
        self.model = ""
        self._provider_name = ""
        if self.backend == "llm":
            provider = self.config.active_provider()
            assert provider is not None, "active_provider() returned None but backend is llm"
            self.model = provider.model
            self._provider_name = provider.name
            self.client = OpenAI(api_key=provider.api_key, base_url=provider.base_url)
        elif not self.backend:
            raise ValueError(
                "未配置可用主 Agent。请配置 llm.api_key 或添加 LLM 提供商 (llcode models add), "
                "或安装可非交互运行的本地 codex。"
            )

    def rebind(self, config: Config, detected: dict[str, AgentInfo] | None = None) -> None:
        """配置变更 (如切换模型/提供商/设置) 后热重绑, 保留对话历史与会话标识。"""
        self.config = config
        if detected is not None:
            self.detected = apply_custom_agents(dict(detected), config.agents)
            self.profiles = available_profiles(self.detected)
            self.tools = _build_tools(list(self.profiles.keys()))
        self.mode = config.orchestrator.default_mode
        self.approval.mode = config.orchestrator.approval_mode
        self.reasoning_effort = config.orchestrator.reasoning_effort or ""
        self._init_client()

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

        prompt = SYSTEM_PROMPT_TEMPLATE.format(profiles=profiles_text, memory=memory_text)
        if self._plan_mode:
            prompt += (
                "\n\n## ⚠ 当前是 Plan 模式 (只读规划)\n"
                "- 只做分析、方案与计划, 用 reply 输出清晰的执行计划。\n"
                "- 不要 dispatch 会修改文件/执行命令的任务; 如需说明步骤, 写在 reply 里。\n"
                "- 可以派只读分析类任务, 但禁止任何写操作。\n"
            )
        return prompt

    def restore_conversation(self, store: SessionStore, conversation_id: str) -> bool:
        """Switch to a persisted conversation without allocating a new session."""
        from ..session.restore import restore_conversation

        return restore_conversation(self, store, conversation_id)

    def reset_session(self) -> None:
        """开启新会话: 清空对话历史与会话级审批 (长期记忆保留)。"""
        import uuid
        self.history = []
        self.approval.reset_session()
        self.cancel_event.clear()
        self._last_user_message = ""
        self.session_id = uuid.uuid4().hex[:12]
        self._conversation = None
        # 创建新的持久会话
        if self.session_store:
            provider_name = self._provider_name or ""
            self._conversation = self.session_store.create_conversation(
                session_id=self.session_id,
                provider=provider_name,
                model=self.model,
                backend=self.backend,
            )

    def _ensure_conversation(self) -> None:
        """确保当前有持久会话实例。"""
        if self.session_store and self._conversation is None:
            provider_name = self._provider_name or ""
            self._conversation = self.session_store.create_conversation(
                session_id=self.session_id,
                provider=provider_name,
                model=self.model,
                backend=self.backend,
            )

    def _persist_message(self, role: str, content: str, **extra) -> None:
        """保存一条消息到持久存储。"""
        if not self.session_store or not self._conversation:
            return
        self._ensure_conversation()
        if self._conversation is None:
            return
        # 首条用户消息 → 自动生成标题
        if role == "user" and self._conversation and not self._conversation.title:
            title = content[:60].strip().replace("\n", " ")
            self.session_store.update_conversation(
                self._conversation.id, title=title,
            )
            self._conversation.title = title
        self.session_store.save_message(
            self._conversation.id, role=role, content=content, **extra,
        )

    def context_tokens(self) -> int:
        """当前对话上下文 token 数: 优先用最近一次 API 返回的真实 prompt_tokens,
        没有时退回到本地 tiktoken 估算。"""
        if self._last_prompt_tokens > 0:
            return self._last_prompt_tokens
        try:
            return count_tokens(self.history, self.model or "gpt-4o")
        except Exception:  # noqa: BLE001
            return 0

    def request_cancel(self) -> None:
        """请求打断当前执行 (协作式: 在子任务之间生效)。"""
        self.cancel_event.set()

    def _record_usage(self, usage: Any) -> None:
        if usage is None:
            return
        pt = getattr(usage, "prompt_tokens", None)
        if pt is None and isinstance(usage, dict):
            pt = usage.get("prompt_tokens")
        if pt:
            self._last_prompt_tokens = int(pt)
        try:
            from ..usage import record_usage_obj
            record_usage_obj("main", self.model, usage, self._provider_name)
        except Exception as e:  # noqa: BLE001
            logger.debug(f"usage 记录失败: {e}")

    def _create(self, messages: list[dict[str, Any]], *, with_tools: bool = True,
                on_reasoning=None, on_content=None):
        """统一的 chat.completions 调用。优先流式 (实时吐思考/正文), 失败回退非流式。
        返回一个有 .content / .tool_calls / .reasoning_content 的消息对象。"""
        assert self.client is not None
        kw: dict[str, Any] = {"model": self.model, "messages": messages, "temperature": 0.3}
        if with_tools:
            kw["tools"] = self.tools
            kw["tool_choice"] = "auto"
        # 先尝试流式
        try:
            return self._stream_create(dict(kw), on_reasoning, on_content)
        except Exception as e:  # noqa: BLE001
            logger.debug(f"流式调用失败, 回退非流式: {e}")
        # 非流式回退
        resp = None
        if self.reasoning_effort:
            try:
                resp = self.client.chat.completions.create(reasoning_effort=self.reasoning_effort, **kw)
            except Exception as e:  # noqa: BLE001
                logger.debug(f"reasoning_effort 不被支持, 回退: {e}")
        if resp is None:
            resp = self.client.chat.completions.create(**kw)
        self._record_usage(getattr(resp, "usage", None))
        return resp.choices[0].message

    def _stream_create(self, kw: dict[str, Any], on_reasoning=None, on_content=None):
        """流式调用并实时回调思考/正文; 返回组装好的 message-like 对象。"""
        from types import SimpleNamespace
        kw["stream"] = True
        kw["stream_options"] = {"include_usage": True}
        if self.reasoning_effort:
            kw["reasoning_effort"] = self.reasoning_effort
        try:
            stream = self.client.chat.completions.create(**kw)
        except Exception:
            kw.pop("reasoning_effort", None)
            stream = self.client.chat.completions.create(**kw)

        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        tcs: dict[int, dict[str, str]] = {}
        usage = None
        for chunk in stream:
            if getattr(chunk, "usage", None):
                usage = chunk.usage
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            rc = getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None)
            if rc:
                reasoning_parts.append(str(rc))
                if on_reasoning:
                    on_reasoning(str(rc))
            if getattr(delta, "content", None):
                content_parts.append(delta.content)
                if on_content:
                    on_content(delta.content)
            for tc in (getattr(delta, "tool_calls", None) or []):
                idx = tc.index if tc.index is not None else 0
                slot = tcs.setdefault(idx, {"id": "", "name": "", "args": ""})
                if tc.id:
                    slot["id"] = tc.id
                fn = getattr(tc, "function", None)
                if fn:
                    if fn.name:
                        slot["name"] = fn.name
                    if fn.arguments:
                        slot["args"] += fn.arguments
        self._record_usage(usage)

        tool_calls = None
        if tcs:
            tool_calls = []
            for idx in sorted(tcs.keys()):
                s = tcs[idx]
                tool_calls.append(SimpleNamespace(
                    id=s["id"] or f"call_{idx}", type="function",
                    function=SimpleNamespace(name=s["name"], arguments=s["args"]),
                ))
        content_text = "".join(content_parts)
        reasoning_text = "".join(reasoning_parts)

        def model_dump(exclude_none=True):
            d: dict[str, Any] = {"role": "assistant", "content": content_text or None}
            if tool_calls:
                d["tool_calls"] = [{"id": t.id, "type": "function",
                                    "function": {"name": t.function.name, "arguments": t.function.arguments}}
                                   for t in tool_calls]
            return {k: v for k, v in d.items() if v is not None} if exclude_none else d

        return SimpleNamespace(content=content_text or None, tool_calls=tool_calls,
                               reasoning_content=reasoning_text or None, model_dump=model_dump)

    def chat(self, user_message: str, on_chunk=None, *,
             plan_mode: bool = False, reasoning_effort: str | None = None,
             on_reasoning=None, on_phase=None, event_sink=None) -> TurnResult:
        """处理用户一条消息, 返回这轮的结果。

        plan_mode: 只读规划, 不执行会改文件的操作。
        reasoning_effort: 本轮思考强度 (覆盖默认), 空字符串表示清除。
        on_reasoning(text): 流式思考过程回调 (实时显示)。
        on_phase(text): 当前阶段/动作回调 (实时显示在对话顶部)。
        """
        self._last_user_message = user_message
        self._plan_mode = plan_mode
        self._on_reasoning = on_reasoning
        self._on_phase = on_phase
        self._event_sink = event_sink
        if reasoning_effort is not None:
            self.reasoning_effort = reasoning_effort
        self.cancel_event.clear()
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
            if self.cancel_event.is_set():
                result.reply_text = result.reply_text or "(已被用户打断)"
                break
            try:
                msg = self._create(messages, on_reasoning=getattr(self, "_on_reasoning", None))
            except Exception as e:
                logger.warning(f"LLM 调用失败: {e}")
                result.reply_text = f"(调用 LLM 失败: {e})"
                break

            # 捕获思考过程 (DeepSeek/GLM 等通过 reasoning_content 暴露)
            rc = getattr(msg, "reasoning_content", None) or getattr(msg, "reasoning", None)
            if rc:
                result.reasoning += (str(rc) + "\n")
            messages.append(msg.model_dump(exclude_none=True))

            # 没有工具调用 -> 用正文收口
            if not msg.tool_calls:
                if msg.content:
                    result.reply_text = msg.content
                break

            # 处理每个工具调用
            reply_was_set = bool(result.reply_text)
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

            # reply 工具被调用了 → 主 Agent 已给出最终回复, 不再走下一轮 LLM
            if result.reply_text and not reply_was_set:
                break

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
            session=self.session_id,
        )
        self.history.append({"role": "user", "content": user_message})
        self.history.append({"role": "assistant", "content": result.reply_text})
        # 持久化消息到 SQLite
        self._persist_message("user", user_message)
        if result.reply_text:
            self._persist_message("assistant", result.reply_text,
                                  reasoning=result.reasoning or None)
        # 自动提炼长期事实 (让它越来越聪明)
        self._auto_remember(user_message, result)
        # 上下文压缩: 超过阈值时自动压缩历史
        self._maybe_compress_history()

        return result

    def _auto_remember(self, user_message: str, result: TurnResult) -> None:
        """每轮结束后, 用一次轻量 LLM 调用提炼 0-3 条值得长期记住的事实。

        只在 LLM 后端可用时执行; 失败静默。已显式 remember 的不重复抽取。
        """
        if self.backend != "llm" or not self.client or self._plan_mode:
            return
        if not result.reply_text or len(user_message) < 6:
            return
        try:
            existing = {(f.subject, f.relation, f.obj) for f in self.memory._load_all_facts()[-40:]}  # noqa: SLF001
            prompt = (
                "从下面这轮对话里抽取 0-3 条值得长期记住的稳定事实/偏好/项目决策, "
                "用 JSON 数组返回, 每项 {subject, relation, obj}。"
                "只记真正稳定、未来有用的; 没有就返回 []。不要解释。\n\n"
                f"用户: {user_message[:500]}\n助手: {result.reply_text[:500]}"
            )
            resp = self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "user", "content": prompt}],
                temperature=0,
                response_format={"type": "json_object"},
            )
            content = resp.choices[0].message.content or "[]"
            data = json.loads(content)
            facts = data if isinstance(data, list) else data.get("facts", [])
            for item in (facts or [])[:3]:
                if not isinstance(item, dict):
                    continue
                subj = str(item.get("subject", "")).strip()
                rel = str(item.get("relation", "")).strip()
                obj = str(item.get("obj", "")).strip()
                if not (subj and rel and obj):
                    continue
                if (subj, rel, obj) in existing:
                    continue
                fact = SemanticFact(subject=subj, relation=rel, obj=obj, confidence=0.8)
                self.memory.add_fact(fact)
                result.facts_remembered.append(fact)
                console.print(f"[dim magenta]自动记住: {subj} {rel} {obj}[/dim magenta]")
        except Exception as e:  # noqa: BLE001
            logger.debug(f"自动提炼事实失败: {e}")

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
            session=self.session_id,
        )
        self.history.append({"role": "user", "content": user_message})
        self.history.append({"role": "assistant", "content": result.reply_text})
        self._persist_message("user", user_message)
        if result.reply_text:
            self._persist_message("assistant", result.reply_text)
        self._maybe_compress_history()
        return result

    def _handle_tool(self, fn: str, args: dict, result: TurnResult, on_chunk=None) -> str:
        """执行单个工具调用 (通过工具注册表分发)。"""
        return handle_tool_call(fn, args, self, result, on_chunk)

    # ── 注册表工具处理器 ─────────────────────────────────────
    # 每个 handler 签名: (self, args, result, on_chunk) -> str
    # 通过 tools.TOOL_REGISTRY 注册, 新增工具只需在此加一个方法 + 一条注册

    def _handle_tool_reply(self, args: dict, result: TurnResult, on_chunk=None) -> str:
        result.reply_text = args.get("text", "")
        console.print(Panel(result.reply_text, title="[bold green]主 Agent 回复[/]", border_style="green"))
        return "已回复用户"

    def _handle_tool_dispatch(self, args: dict, result: TurnResult, on_chunk=None) -> str:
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

    def _handle_tool_remember(self, args: dict, result: TurnResult, on_chunk=None) -> str:
        fact = SemanticFact(
            subject=args.get("subject", "user"),
            relation=args.get("relation", ""),
            obj=args.get("obj", ""),
        )
        self.memory.add_fact(fact)
        result.facts_remembered.append(fact)
        console.print(f"[magenta]记忆已存:[/magenta] {fact.subject} {fact.relation} {fact.obj}")
        return "已记住"

    def _handle_tool_set_project(self, args: dict, result: TurnResult, on_chunk=None) -> str:
        name = args.get("name", "global")
        brief = args.get("brief", "")
        self.memory.core.current_project = name
        self.memory.core.project_brief = brief
        self.memory.save_core()
        result.project_changed = (name, brief)
        console.print(f"[blue]项目切换:[/blue] {name} — {brief}")
        return f"当前项目设为 {name}"

    def _handle_tool_plan_tasks(self, args: dict, result: TurnResult, on_chunk=None) -> str:
        return self._plan_runner.execute_plan_tasks(
            args, result, on_chunk, event_sink=getattr(self, "_event_sink", None),
        )

    def _handle_tool_run_procedure(self, args: dict, result: TurnResult, on_chunk=None) -> str:
        return self._plan_runner.execute_procedure(
            args, result, on_chunk, event_sink=getattr(self, "_event_sink", None),
        )

    def _handle_tool_run_command(self, args: dict, result: TurnResult, on_chunk=None) -> str:
        return self._handle_builtin_tool("run_command", args)

    def _handle_tool_read_file(self, args: dict, result: TurnResult, on_chunk=None) -> str:
        return self._handle_builtin_tool("read_file", args)

    def _handle_tool_write_file(self, args: dict, result: TurnResult, on_chunk=None) -> str:
        return self._handle_builtin_tool("write_file", args)

    def _handle_tool_list_dir(self, args: dict, result: TurnResult, on_chunk=None) -> str:
        return self._handle_builtin_tool("list_dir", args)

    def _builtin_executor(self) -> BuiltinToolExecutor:
        return BuiltinToolExecutor(
            BuiltinToolContext(
                approval=self.approval,
                config=self.config,
                memory=self.memory,
                plan_mode=self._plan_mode,
                cancel_event=self.cancel_event,
                on_phase=getattr(self, "_on_phase", None),
            )
        )

    def _handle_builtin_tool(self, fn: str, args: dict) -> str:
        return self._builtin_executor().dispatch(fn, args)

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
        if self.cancel_event.is_set():
            return AgentRunResult(agent=agent, success=False, error="已被用户打断")
        # Plan 模式: 写操作直接拦截
        if self._plan_mode and agent in {"codex", "opencode"} and self.approval._is_write_task(task):  # noqa: SLF001
            return AgentRunResult(agent=agent, success=False,
                                  error="Plan 模式下禁止写操作 (仅规划)")
        # 注入 Git 上下文
        try:
            from ..agents.git_context import GitContext
            git = GitContext()
            if git.is_git:
                task = task + "\n\n" + git.for_prompt
        except Exception:  # noqa: BLE001
            pass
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
        adapter = self._configured_adapter_for(agent, read_only=self._plan_mode)
        result = run_adapter(adapter, task, on_chunk=on_chunk)
        # 尽力记录子 agent 的 token 用量
        try:
            from ..usage import record_agent_output_usage
            record_agent_output_usage(agent, result.output)
        except Exception:  # noqa: BLE001
            pass
        # 结构化落盘: 记录每次子 agent 调用的状态/日志
        try:
            log_agent_call(
                self.config.runtime.runs_root if hasattr(self.config.runtime, "runs_root") else "./data/runs",
                agent=agent, task=task, success=result.success,
                elapsed=result.elapsed, error=result.error,
                summary=result.summary, output=result.output,
                project=self.memory.core.current_project,
            )
        except Exception as e:  # noqa: BLE001
            logger.debug(f"agent 调用日志写入失败: {e}")
        return result
