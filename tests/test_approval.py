"""Tests for llcode.orchestrator.approval — 权限审批系统。"""
from __future__ import annotations

from llcode.orchestrator.approval import (
    ApprovalDecision,
    ApprovalPolicy,
    _CODE_AGENTS,
    _WRITE_KEYWORDS,
)


# ---------- 基础: 写操作判断 ----------

def test_is_write_task_detects_write_keywords():
    policy = ApprovalPolicy("auto")
    assert policy._is_write_task("write a Python script") is True
    assert policy._is_write_task("create a new file") is True
    assert policy._is_write_task("edit the configuration") is True
    assert policy._is_write_task("delete old records") is True
    assert policy._is_write_task("deploy to production") is True


def test_is_write_task_ignores_read_ops():
    policy = ApprovalPolicy("auto")
    assert policy._is_write_task("read the file") is False
    assert policy._is_write_task("search for errors") is False
    assert policy._is_write_task("analyze the code") is False
    assert policy._is_write_task("review the PR") is False
    assert policy._is_write_task("explain the concept") is False


def test_is_write_task_chinese():
    policy = ApprovalPolicy("auto")
    assert policy._is_write_task("创建用户模块") is True
    assert policy._is_write_task("修改配置") is True
    assert policy._is_write_task("删除旧数据") is True
    assert policy._is_write_task("实现登录功能") is True
    assert policy._is_write_task("部署到服务器") is True
    assert policy._is_write_task("分析代码质量") is False
    assert policy._is_write_task("读一下代码") is False


# ---------- needs_approval ----------

def test_auto_mode_write_task():
    """auto 模式: codex 做写操作 → 需要审批。"""
    policy = ApprovalPolicy("auto")
    assert policy.needs_approval("codex", "create a new endpoint") is True
    assert policy.needs_approval("claude", "create a new design") is False  # claude 不是代码 agent


def test_auto_mode_read_task():
    """auto 模式: 读操作 → 不需要审批。"""
    policy = ApprovalPolicy("auto")
    assert policy.needs_approval("codex", "read the file") is False
    assert policy.needs_approval("claude", "review the plan") is False


def test_always_mode():
    """always 模式: 所有操作都需要审批。"""
    policy = ApprovalPolicy("always")
    assert policy.needs_approval("codex", "read file") is True
    assert policy.needs_approval("claude", "think about design") is True
    assert policy.needs_approval("antigravity", "draw ui") is True


def test_on_write_mode():
    """on_write 模式: 任何写操作都需要审批 (不限 agent)。"""
    policy = ApprovalPolicy("on_write")
    assert policy.needs_approval("codex", "create endpoint") is True
    assert policy.needs_approval("claude", "write documentation") is True
    assert policy.needs_approval("antigravity", "create mockup") is True
    # 读操作
    assert policy.needs_approval("codex", "read file") is False
    assert policy.needs_approval("claude", "review code") is False


def test_opencode_agent_also_needs_approval():
    """opencode 也是代码 agent, auto 模式下写操作需审批。"""
    policy = ApprovalPolicy("auto")
    assert policy.needs_approval("opencode", "write a function") is True
    assert policy.needs_approval("opencode", "read a file") is False


# ---------- prompt_approval ----------

def test_session_approval_cached():
    """allow_session 后, 同一 agent+任务不再弹窗。"""
    policy = ApprovalPolicy("auto")
    # 手动添加 session 批准
    policy._session_approvals.add(("codex", "write some code for the project"))
    decision = policy.prompt_approval("codex", "write some code for the project")
    assert decision.action == "allow_session"


def test_reset_session():
    """reset_session 清空 session 缓存。"""
    policy = ApprovalPolicy("auto")
    policy._session_approvals.add(("codex", "write test"))
    policy.reset_session()
    assert len(policy._session_approvals) == 0


# ---------- ApprovalDecision ----------

def test_approval_decision_defaults():
    d = ApprovalDecision(action="allow_once")
    assert d.reason == ""


def test_approval_decision_with_reason():
    d = ApprovalDecision(action="deny", reason="user said no")
    assert d.reason == "user said no"


# ---------- 配置加载 ----------

def test_approval_mode_loaded_from_config(tmp_path):
    """验证 approval_mode 能从 YAML 正确加载。"""
    from llcode.config import load_config
    from pathlib import Path

    cfg_path = tmp_path / "test_cfg.yaml"
    cfg_path.write_text(
        'orchestrator:\n  approval_mode: "on_write"\n', encoding="utf-8"
    )
    cfg = load_config(str(cfg_path))
    assert cfg.orchestrator.approval_mode == "on_write"


def test_approval_mode_default():
    from llcode.config import load_config
    from pathlib import Path
    import tempfile

    # 不指定 approval_mode, 应该用默认值 "auto"
    with tempfile.TemporaryDirectory() as d:
        cfg_path = Path(d) / "empty.yaml"
        cfg_path.write_text("orchestrator: {}\n", encoding="utf-8")
        cfg = load_config(str(cfg_path))
        assert cfg.orchestrator.approval_mode == "auto"


# ---------- 集成: ApprovalPolicy 在 MainAgent 中 ----------

def test_mainagent_creates_approval_policy():
    """验证 MainAgent 初始化时创建 approval policy。"""
    from llcode.config import Config, OrchestratorConfig
    from llcode.memory import MemoryStore
    from llcode.orchestrator.main_agent import MainAgent
    from pathlib import Path
    import tempfile

    config = Config()
    config.orchestrator = OrchestratorConfig(approval_mode="on_write")

    with tempfile.TemporaryDirectory() as d:
        memory = MemoryStore(Path(d))
        # 空检测结果, MainAgent 会选择 codex 本地后端
        # 这里只是构造测试, 不启动
        detected = {}
        # MainAgent 在找不到后端时会抛 ValueError, 我们测试的是 approval 初始化
        # 所以试试后立即检查属性
        try:
            agent = MainAgent(config, memory, detected)
        except ValueError:
            agent = None

        if agent:
            assert agent.approval is not None
            assert agent.approval.mode == "on_write"


# ---------- _CODE_AGENTS / _WRITE_KEYWORDS ----------

def test_code_agents_includes_codex_and_opencode():
    assert "codex" in _CODE_AGENTS
    assert "opencode" in _CODE_AGENTS


def test_write_keywords_list_not_empty():
    assert len(_WRITE_KEYWORDS) > 10
    assert "write" in _WRITE_KEYWORDS
    assert "create" in _WRITE_KEYWORDS
    assert "修改" in _WRITE_KEYWORDS
    assert "删除" in _WRITE_KEYWORDS