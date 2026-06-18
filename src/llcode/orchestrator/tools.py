"""主 Agent 工具注册表 — 插件式接入新工具/模块。

每个工具注册一个 ToolDef，包含:
- name: LLM 看到的工具名
- schema: function calling 的 schema 片段 (description + parameters)
- handler: MainAgent 上处理该工具的方法名

新增工具: 在 TOOL_REGISTRY 加一条条目，在 MainAgent 上加同名方法即可。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolDef:
    """一个可被 LLM function calling 调用的工具定义。"""
    name: str
    description: str
    parameters: dict[str, Any]
    handler: str  # MainAgent 上处理此调用的方法名
    required: list[str] = field(default_factory=list)


# ── 工具注册表 (全局, 支持外部模块追加) ────────────────────────
TOOL_REGISTRY: list[ToolDef] = []


def register(tool: ToolDef) -> ToolDef:
    """注册一个工具到全局注册表。"""
    TOOL_REGISTRY.append(tool)
    return tool


# ── 内置工具定义 ────────────────────────────────────────────────

register(ToolDef(
    name="reply",
    description="直接回复用户。用于闲聊、问答、或任务完成后给用户总结。",
    parameters={
        "type": "object",
        "properties": {
            "text": {"type": "string", "description": "要回复给用户的完整内容"},
        },
    },
    required=["text"],
    handler="_handle_tool_reply",
))

register(ToolDef(
    name="dispatch",
    description=(
        "把一个任务派给某个子 agent 执行。一次只派一个 agent 一个任务。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "agent": {
                "type": "string",
                "description": "目标子 agent 名: {agent_desc}",
                "enum": ["{agent_enum}"],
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
    },
    required=["agent", "task", "reason"],
    handler="_handle_tool_dispatch",
))

register(ToolDef(
    name="plan_tasks",
    description=(
        "把复合任务拆成多个子任务, 每个子任务指定 agent 和依赖关系。"
        "系统会自动优化计划(agent匹配度/依赖/粒度)再执行。"
    ),
    parameters={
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
                        "agent": {
                            "type": "string",
                            "description": "子 agent 名: {agent_desc}",
                            "enum": ["{agent_enum}"],
                        },
                        "depends_on": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "前置任务 id",
                        },
                        "max_retries": {
                            "type": "integer",
                            "description": "最大重试次数(含首次, 1=不重试, 默认1)",
                            "default": 1,
                        },
                        "fallback_agent": {
                            "type": "string",
                            "description": "重试全部失败后换这个 agent (空=不换, 系统也会自动建议)",
                            "default": "",
                        },
                    },
                    "required": ["id", "name", "description", "agent", "depends_on"],
                },
            },
            "reasoning": {"type": "string", "description": "为什么这样分工(给用户看)"},
        },
    },
    required=["tasks", "reasoning"],
    handler="_handle_tool_plan_tasks",
))

register(ToolDef(
    name="remember",
    description="把一条稳定的事实或偏好写进长期记忆。",
    parameters={
        "type": "object",
        "properties": {
            "subject": {"type": "string", "description": "主体, 如 user / 项目名"},
            "relation": {"type": "string", "description": "关系, 如 偏好/技术栈/环境"},
            "obj": {"type": "string", "description": "客体/值"},
        },
    },
    required=["subject", "relation", "obj"],
    handler="_handle_tool_remember",
))

register(ToolDef(
    name="set_project",
    description="切换或新建当前正在做的项目(更新工作记忆)。",
    parameters={
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "项目名"},
            "brief": {"type": "string", "description": "一句话项目简介"},
        },
    },
    required=["name", "brief"],
    handler="_handle_tool_set_project",
))

register(ToolDef(
    name="run_procedure",
    description=(
        "执行一个已保存的可复用流程(L4程序记忆)。如果你觉得用户请求匹配了"
        "某个已有流程, 就用这个执行。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "流程名称 (如 '部署 FastAPI')"},
            "reason": {"type": "string", "description": "为什么选这个流程 (给用户看)"},
        },
    },
    required=["name", "reason"],
    handler="_handle_tool_run_procedure",
))

register(ToolDef(
    name="run_command",
    description=(
        "在本机执行一条 shell 命令并拿到输出。用于运行代码/脚本、截图、查看系统、"
        "装包等简单直接的操作。复杂的多步编码任务才派给 codex。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": "要执行的命令 (Windows 上是 PowerShell/cmd 命令)",
            },
            "reason": {"type": "string", "description": "这条命令做什么 (一句话, 给用户看)"},
        },
    },
    required=["command", "reason"],
    handler="_handle_tool_run_command",
))

register(ToolDef(
    name="read_file",
    description="读取本机一个文件的内容。",
    parameters={
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "文件路径 (相对或绝对)"},
        },
    },
    required=["path"],
    handler="_handle_tool_read_file",
))

register(ToolDef(
    name="write_file",
    description="把内容写入本机一个文件 (覆盖)。用于自己写代码/配置/文档。",
    parameters={
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "文件路径"},
            "content": {"type": "string", "description": "完整文件内容"},
        },
    },
    required=["path", "content"],
    handler="_handle_tool_write_file",
))

register(ToolDef(
    name="list_dir",
    description="列出一个目录下的文件/子目录。",
    parameters={
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "目录路径 (默认当前目录)"},
        },
    },
    required=[],
    handler="_handle_tool_list_dir",
))


# ── 构建 LLM 可用的 tools 列表 ─────────────────────────────────

def build_tool_schemas(agent_names: list[str]) -> list[dict[str, Any]]:
    """根据可用 agent 动态构建 function-calling 工具描述列表。"""
    agent_desc = " / ".join(agent_names)
    agent_enum = agent_names or ["codex", "claude", "zcode", "antigravity"]

    tools: list[dict[str, Any]] = []
    for td in TOOL_REGISTRY:
        props = _resolve_properties(td.parameters.get("properties", {}), agent_desc, agent_enum)
        schema = {
            "type": "function",
            "function": {
                "name": td.name,
                "description": td.description,
                "parameters": {
                    "type": td.parameters.get("type", "object"),
                    "properties": props,
                    "required": td.required,
                },
            },
        }
        tools.append(schema)
    return tools


def _resolve_properties(
    props: dict[str, Any],
    agent_desc: str,
    agent_enum: list[str],
) -> dict[str, Any]:
    """递归解析 properties 中的 {agent_desc} / {agent_enum} 占位符。"""
    import copy

    result = copy.deepcopy(props)
    for key, val in result.items():
        if isinstance(val, dict):
            if "description" in val and "{agent_desc}" in val["description"]:
                val["description"] = val["description"].replace("{agent_desc}", agent_desc)
            if "enum" in val and "{agent_enum}" in val["enum"]:
                val["enum"] = agent_enum
            # 递归处理 items (嵌套的 tasks 定义)
            if "items" in val and isinstance(val["items"], dict):
                _resolve_properties(val["items"].get("properties", {}), agent_desc, agent_enum)
    return result


# ── 工具调用分发 ────────────────────────────────────────────────

def handle_tool_call(name: str, args: dict, agent, result, on_chunk) -> str:
    """通过注册表分发给 MainAgent 上的对应方法。

    Args:
        name: 工具名
        args: 解析后的参数字典
        agent: MainAgent 实例
        result: TurnResult 实例 (会被方法修改)
        on_chunk: 流式回调

    Returns:
        给 LLM 的结果文本
    """
    for td in TOOL_REGISTRY:
        if td.name == name:
            handler = getattr(agent, td.handler, None)
            if handler is None:
                return f"错误: 工具 {name} 的处理器 {td.handler} 未在 MainAgent 上实现"
            return handler(args, result, on_chunk)
    return f"未知工具: {name}"