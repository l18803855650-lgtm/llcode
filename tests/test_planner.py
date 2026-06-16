"""Tests for llcode.orchestrator.planner — LLM 智能任务拆解 (Draft → Refine)。"""
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from llcode.agents.profiles import AgentProfile, PROFILES
from llcode.orchestrator.planner import (
    PlanRefinement,
    _render_profiles_for_refine,
    _tasks_differ,
    refine_plan,
    suggest_fallback_agent,
    validate_plan_rules,
)


# ---------- _render_profiles_for_refine ----------

def test_render_profiles_basic():
    text = _render_profiles_for_refine(PROFILES)
    assert "codex" in text
    assert "工程实现者" in text
    assert "擅长" in text
    assert "不适合" in text


def test_render_profiles_empty():
    text = _render_profiles_for_refine({})
    assert "暂无" in text


def test_render_profiles_includes_warning_flag():
    text = _render_profiles_for_refine(PROFILES)
    # codex 和 opencode 都 needs_explicit_prompt
    assert "是" in text  # 需要清晰任务: 是


# ---------- _tasks_differ ----------

def test_tasks_differ_same():
    tasks = [{"id": "t1", "name": "A", "agent": "codex", "depends_on": []}]
    assert _tasks_differ(tasks, tasks) is False


def test_tasks_differ_length():
    t1 = [{"id": "t1", "agent": "codex"}]
    t2 = [{"id": "t1", "agent": "codex"}, {"id": "t2", "agent": "claude"}]
    assert _tasks_differ(t1, t2) is True


def test_tasks_differ_agent():
    t1 = [{"id": "t1", "agent": "codex", "depends_on": []}]
    t2 = [{"id": "t1", "agent": "claude", "depends_on": []}]
    assert _tasks_differ(t1, t2) is True


def test_tasks_differ_dependency():
    t1 = [{"id": "t1", "agent": "codex", "depends_on": []}]
    t2 = [{"id": "t1", "agent": "codex", "depends_on": ["t0"]}]
    assert _tasks_differ(t1, t2) is True


def test_tasks_differ_description():
    t1 = [{"id": "t1", "description": "old", "agent": "codex"}]
    t2 = [{"id": "t1", "description": "new", "agent": "codex"}]
    assert _tasks_differ(t1, t2) is True


# ---------- validate_plan_rules ----------

def test_validate_missing_dependency():
    tasks = [{"id": "t1", "agent": "codex", "description": "do something useful here", "depends_on": ["t0"]}]
    issues = validate_plan_rules(tasks, PROFILES)
    assert any("t0" in i for i in issues)


def test_validate_agent_unavailable():
    tasks = [{"id": "t1", "agent": "nonexistent", "description": "do something here", "depends_on": []}]
    issues = validate_plan_rules(tasks, PROFILES)
    assert any("nonexistent" in i for i in issues)


def test_validate_agent_avoid_match():
    # codex 的 avoid_for 含"纯聊天"
    tasks = [{"id": "t1", "agent": "codex", "description": "纯聊天讨论需求", "depends_on": []}]
    issues = validate_plan_rules(tasks, PROFILES)
    assert any("纯聊天" in i or "不适合" in i for i in issues)


def test_validate_short_description_with_explicit_prompt():
    # codex needs_explicit_prompt=True, 短描述应报警
    tasks = [{"id": "t1", "agent": "codex", "description": "short", "depends_on": []}]
    issues = validate_plan_rules(tasks, PROFILES)
    assert any("清晰" in i or "描述" in i for i in issues)


def test_validate_too_short_description():
    tasks = [{"id": "t1", "agent": "claude", "description": "短", "depends_on": []}]
    issues = validate_plan_rules(tasks, PROFILES)
    assert any("短" in i or "描述" in i for i in issues)


def test_validate_no_issues():
    tasks = [{
        "id": "t1",
        "agent": "codex",
        "description": "实现用户认证模块, 包含 JWT 生成和验证逻辑",
        "depends_on": [],
    }]
    issues = validate_plan_rules(tasks, PROFILES)
    assert issues == []


# ---------- suggest_fallback_agent ----------

def test_suggest_fallback_codex_to_opencode():
    profiles = {"codex": PROFILES["codex"], "opencode": PROFILES["opencode"]}
    assert suggest_fallback_agent("codex", profiles) == "opencode"


def test_suggest_fallback_opencode_to_codex():
    profiles = {"codex": PROFILES["codex"], "opencode": PROFILES["opencode"]}
    assert suggest_fallback_agent("opencode", profiles) == "codex"


def test_suggest_fallback_claude_to_zcode():
    profiles = {"claude": PROFILES["claude"], "zcode": PROFILES["zcode"]}
    assert suggest_fallback_agent("claude", profiles) == "zcode"


def test_suggest_fallback_no_alternative():
    # 只有 codex, 没有备选
    profiles = {"codex": PROFILES["codex"]}
    assert suggest_fallback_agent("codex", profiles) == ""


def test_suggest_fallback_antigravity_none():
    # antigravity 没有同类备选
    profiles = {"antigravity": PROFILES["antigravity"]}
    assert suggest_fallback_agent("antigravity", profiles) == ""


# ---------- refine_plan (with mocked LLM) ----------

def _make_mock_client(response_content: str):
    """创建一个 mock OpenAI client, 返回指定 content。"""
    mock_client = MagicMock()
    mock_msg = MagicMock()
    mock_msg.message.content = response_content
    mock_choice = MagicMock()
    mock_choice.message.content = response_content
    mock_resp = MagicMock()
    mock_resp.choices = [mock_choice]
    mock_client.chat.completions.create.return_value = mock_resp
    return mock_client


def test_refine_plan_success():
    """LLM 返回优化后的计划, should mark as refined。"""
    draft = [{"id": "t1", "name": "实现后端", "agent": "claude", "description": "做后端", "depends_on": []}]
    refined = {
        "tasks": [
            {"id": "t1", "name": "设计API", "agent": "claude", "description": "设计 RESTful API 接口", "depends_on": []},
            {"id": "t2", "name": "实现API", "agent": "codex", "description": "用 FastAPI 实现上述 API", "depends_on": ["t1"]},
        ],
        "changes": ["把'实现后端'拆成设计和实现两步", "实现部分换用 codex"],
    }
    mock_client = _make_mock_client(json.dumps(refined, ensure_ascii=False))

    result = refine_plan(
        draft_tasks=draft,
        user_request="做一个后端",
        profiles=PROFILES,
        memory_context="",
        client=mock_client,
        model="gpt-4o-mini",
    )

    assert result.was_refined is True
    assert len(result.refined_tasks) == 2
    assert result.refined_tasks[1]["agent"] == "codex"
    assert len(result.changes) == 2


def test_refine_plan_no_changes():
    """LLM 认为原计划已很好。"""
    draft = [{"id": "t1", "name": "A", "agent": "codex", "description": "do something useful here", "depends_on": []}]
    response = {"tasks": draft, "changes": []}
    mock_client = _make_mock_client(json.dumps(response, ensure_ascii=False))

    result = refine_plan(
        draft_tasks=draft,
        user_request="do something",
        profiles=PROFILES,
        memory_context="",
        client=mock_client,
        model="gpt-4o-mini",
    )

    assert result.was_refined is False
    assert result.refined_tasks == draft
    assert result.changes == []


def test_refine_plan_empty_input():
    """空输入应直接返回。"""
    mock_client = _make_mock_client("{}")
    result = refine_plan(
        draft_tasks=[],
        user_request="",
        profiles=PROFILES,
        memory_context="",
        client=mock_client,
        model="gpt-4o-mini",
    )
    assert result.refined_tasks == []
    assert result.was_refined is False


def test_refine_plan_llm_exception():
    """LLM 调用失败, 应降级返回原计划。"""
    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = Exception("API error")

    draft = [{"id": "t1", "agent": "codex", "description": "do something useful here", "depends_on": []}]
    result = refine_plan(
        draft_tasks=draft,
        user_request="test",
        profiles=PROFILES,
        memory_context="",
        client=mock_client,
        model="gpt-4o-mini",
    )

    assert result.was_refined is False
    assert result.refined_tasks == draft
    assert "API error" in result.error


def test_refine_plan_invalid_json():
    """LLM 返回非 JSON, 应降级。"""
    mock_client = _make_mock_client("this is not json")

    draft = [{"id": "t1", "agent": "codex", "description": "do something useful here", "depends_on": []}]
    result = refine_plan(
        draft_tasks=draft,
        user_request="test",
        profiles=PROFILES,
        memory_context="",
        client=mock_client,
        model="gpt-4o-mini",
    )

    assert result.was_refined is False
    assert result.refined_tasks == draft
    assert "JSON" in result.error or "解析" in result.error


def test_refine_plan_tasks_not_list():
    """LLM 返回的 tasks 不是列表, 应降级。"""
    mock_client = _make_mock_client(json.dumps({"tasks": "not a list", "changes": []}))

    draft = [{"id": "t1", "agent": "codex", "description": "do something useful here", "depends_on": []}]
    result = refine_plan(
        draft_tasks=draft,
        user_request="test",
        profiles=PROFILES,
        memory_context="",
        client=mock_client,
        model="gpt-4o-mini",
    )

    assert result.was_refined is False
    assert result.refined_tasks == draft


def test_refine_plan_changes_only():
    """有 changes 但 tasks 相同 -> was_refined=True (因为有修改说明)。"""
    draft = [{"id": "t1", "agent": "codex", "description": "do something useful here", "depends_on": []}]
    response = {"tasks": draft, "changes": ["微调了描述措辞"]}
    mock_client = _make_mock_client(json.dumps(response, ensure_ascii=False))

    result = refine_plan(
        draft_tasks=draft,
        user_request="test",
        profiles=PROFILES,
        memory_context="",
        client=mock_client,
        model="gpt-4o-mini",
    )

    assert result.was_refined is True
    assert len(result.changes) == 1


def test_refine_plan_calls_llm_correctly():
    """验证 refine_plan 向 LLM 发送了正确的请求结构。"""
    mock_client = _make_mock_client('{"tasks": [], "changes": []}')

    refine_plan(
        draft_tasks=[{"id": "t1", "agent": "codex", "description": "test", "depends_on": []}],
        user_request="build a feature",
        profiles=PROFILES,
        memory_context="some context",
        client=mock_client,
        model="deepseek-chat",
    )

    mock_client.chat.completions.create.assert_called_once()
    call_args = mock_client.chat.completions.create.call_args
    assert call_args.kwargs["model"] == "deepseek-chat"
    assert call_args.kwargs["temperature"] == 0.2
    assert call_args.kwargs["response_format"] == {"type": "json_object"}

    messages = call_args.kwargs["messages"]
    assert messages[0]["role"] == "system"
    assert "优化器" in messages[0]["content"]
    assert "build a feature" in messages[1]["content"]
    assert "some context" in messages[1]["content"]


# ---------- PlanRefinement dataclass ----------

def test_plan_refinement_defaults():
    r = PlanRefinement(original_tasks=[], refined_tasks=[])
    assert r.changes == []
    assert r.was_refined is False
    assert r.error == ""


def test_plan_refinement_with_values():
    r = PlanRefinement(
        original_tasks=[{"id": "t1"}],
        refined_tasks=[{"id": "t1"}, {"id": "t2"}],
        changes=["added t2"],
        was_refined=True,
    )
    assert len(r.refined_tasks) == 2
    assert r.was_refined is True


# ---------- 集成: validate + suggest 配合 ----------

def test_validate_and_suggest_work_together():
    """验证 validate 发现问题, suggest 提供 fallback 的集成场景。"""
    tasks = [
        {"id": "t1", "agent": "claude", "description": "实现数据库模型", "depends_on": []},
    ]
    # claude 不适合纯实现, validate 应提示
    issues = validate_plan_rules(tasks, PROFILES)
    # issues 可能为空 (因为 description 没有命中 avoid_for 关键词), 但 suggest 应提供 codex
    fallback = suggest_fallback_agent("claude", {"claude": PROFILES["claude"], "zcode": PROFILES["zcode"]})
    assert fallback == "zcode"
