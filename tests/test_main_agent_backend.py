from __future__ import annotations

from llcode.agents.detector import AgentInfo
from llcode.agents.runner import AgentRunResult
from llcode.config import Config, is_real_llm_api_key
from llcode.memory import MemoryStore
from llcode.orchestrator import MainAgent
from llcode.feishu.bridge import FeishuBridge


def _codex_ready() -> dict[str, AgentInfo]:
    return {
        "codex": AgentInfo(
            name="codex",
            found=True,
            path="codex",
            version="codex-cli test",
            non_interactive_ok=True,
            status="ready",
        )
    }


def test_placeholder_llm_key_is_not_real():
    assert is_real_llm_api_key("") is False
    assert is_real_llm_api_key("sk-xxxxxxxxxxxxxxxxxxxxxxxx") is False
    assert is_real_llm_api_key("sk-REPLACE_WITH_YOUR_KEY") is False
    assert is_real_llm_api_key("sk-live") is True


def test_main_agent_uses_local_codex_when_llm_key_missing(tmp_path, monkeypatch):
    cfg = Config()
    cfg.memory.root = str(tmp_path / "memory")
    cfg.llm.api_key = ""
    memory = MemoryStore(cfg.memory_root_path)

    def fake_run_adapter(adapter, prompt, on_chunk=None):
        assert adapter.name == "codex"
        assert "--sandbox read-only" in adapter.command
        assert "不要修改文件" in prompt
        return AgentRunResult(agent="codex", success=True, summary="本地 codex 回复")

    monkeypatch.setattr("llcode.orchestrator.main_agent.run_adapter", fake_run_adapter)

    agent = MainAgent(cfg, memory, _codex_ready())
    result = agent.chat("你好")

    assert agent.backend == "codex"
    assert result.backend == "codex"
    assert result.reply_text == "本地 codex 回复"


def test_feishu_status_accepts_local_codex_reply_backend(tmp_path, monkeypatch):
    cfg = Config()
    cfg.llm.api_key = ""
    bridge = FeishuBridge(
        cfg,
        state_path=tmp_path / "feishu_state.json",
        memory_factory=lambda project: MemoryStore(tmp_path / "memory"),
        detection_path=tmp_path / "detection.json",
    )
    monkeypatch.setattr("llcode.feishu.bridge.detect_all", _codex_ready)

    status = bridge.status()

    assert status.reply_ready is True
    assert status.reply_backend == "codex"
