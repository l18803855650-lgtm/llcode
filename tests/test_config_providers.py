"""Tests for v0.3 multi-provider config system."""
from __future__ import annotations

import os
from pathlib import Path

import pytest
import yaml

from llcode.config import (
    CONFIG_DIR,
    LLMProvider,
    Config,
    MemoryConfig,
    OrchestratorConfig,
    _deep_merge,
    _load_yaml,
    is_real_llm_api_key,
    load_config,
    save_provider_to_config,
)


# ── is_real_llm_api_key ────────────────────────────────────

class TestIsRealApiKey:
    def test_empty_string(self):
        assert is_real_llm_api_key("") is False

    def test_none_like(self):
        assert is_real_llm_api_key(None) is False  # type: ignore

    def test_placeholder_upper(self):
        assert is_real_llm_api_key("SK-REPLACE_WITH_YOUR_KEY") is False

    def test_placeholder_x(self):
        assert is_real_llm_api_key("sk-xxxxxxxxxxxxxxxxxxxxxxxx") is False

    def test_real_key(self):
        assert is_real_llm_api_key("sk-abc123def456ghi789jkl012mno345") is True

    def test_glm_style_key(self):
        assert is_real_llm_api_key("abcdef.12345678") is True

    def test_glm_style_placeholder(self):
        assert is_real_llm_api_key("abcdef.xxxxxxxx") is False

    def test_whitespace_only(self):
        assert is_real_llm_api_key("   ") is False


# ── LLMProvider ────────────────────────────────────────────

class TestLLMProvider:
    def test_is_real_key_true(self):
        p = LLMProvider(name="test", api_key="sk-real-key-12345")
        assert p.is_real_key is True

    def test_is_real_key_false(self):
        p = LLMProvider(name="test", api_key="")
        assert p.is_real_key is False

    def test_is_real_key_placeholder(self):
        p = LLMProvider(name="test", api_key="sk-xxxxxxxxxxxxxxxxxxxxxxxx")
        assert p.is_real_key is False

    def test_defaults(self):
        p = LLMProvider(name="default")
        assert p.base_url == "https://api.openai.com/v1"
        assert p.model == "gpt-4o-mini"
        assert p.max_tokens == 128000


# ── Config.active_provider ─────────────────────────────────

class TestActiveProvider:
    def test_no_providers_no_llm(self):
        cfg = Config()
        assert cfg.active_provider() is None

    def test_old_llm_field_fallback(self):
        cfg = Config()
        cfg.llm.api_key = "sk-real-key-12345"
        cfg.llm.base_url = "https://api.custom.com/v1"
        cfg.llm.model = "gpt-4o"
        provider = cfg.active_provider()
        assert provider is not None
        assert provider.name == "default"
        assert provider.api_key == "sk-real-key-12345"
        assert provider.base_url == "https://api.custom.com/v1"
        assert provider.model == "gpt-4o"

    def test_providers_take_priority(self):
        cfg = Config()
        cfg.llm.api_key = "sk-old-key"
        cfg.providers["deepseek"] = LLMProvider(
            name="deepseek",
            base_url="https://api.deepseek.com/v1",
            api_key="sk-deepseek-real-key",
            model="deepseek-chat",
        )
        provider = cfg.active_provider()
        assert provider is not None
        assert provider.name == "deepseek"
        assert provider.model == "deepseek-chat"

    def test_main_provider_specified(self):
        cfg = Config()
        cfg.orchestrator.main_provider = "zhipu"
        cfg.providers["deepseek"] = LLMProvider(
            name="deepseek", api_key="sk-deepseek-key-real",
        )
        cfg.providers["zhipu"] = LLMProvider(
            name="zhipu", api_key="sk-zhipu-key-real", model="glm-4-plus",
        )
        provider = cfg.active_provider()
        assert provider is not None
        assert provider.name == "zhipu"

    def test_main_provider_specified_but_no_real_key(self):
        """main_provider 指定的提供商没有真实 key → 继续找其他。"""
        cfg = Config()
        cfg.orchestrator.main_provider = "zhipu"
        cfg.providers["zhipu"] = LLMProvider(
            name="zhipu", api_key="", model="glm-4-plus",
        )
        cfg.providers["deepseek"] = LLMProvider(
            name="deepseek", api_key="sk-deepseek-key-real",
        )
        provider = cfg.active_provider()
        assert provider is not None
        assert provider.name == "deepseek"

    def test_first_real_key_wins(self):
        """没有指定 main_provider → 第一个有真实 key 的。"""
        cfg = Config()
        cfg.providers["empty"] = LLMProvider(name="empty", api_key="")
        cfg.providers["deepseek"] = LLMProvider(
            name="deepseek", api_key="sk-deepseek-real",
        )
        cfg.providers["openai"] = LLMProvider(
            name="openai", api_key="sk-openai-real",
        )
        provider = cfg.active_provider()
        assert provider is not None
        assert provider.name == "deepseek"


# ── _deep_merge ────────────────────────────────────────────

class TestDeepMerge:
    def test_simple_override(self):
        base = {"a": 1, "b": 2}
        override = {"b": 3, "c": 4}
        result = _deep_merge(base, override)
        assert result == {"a": 1, "b": 3, "c": 4}

    def test_nested_dict_merge(self):
        base = {"llm": {"api_key": "old", "model": "gpt-3"}}
        override = {"llm": {"api_key": "new"}}
        result = _deep_merge(base, override)
        assert result == {"llm": {"api_key": "new", "model": "gpt-3"}}

    def test_providers_merge(self):
        base = {"providers": {"openai": {"api_key": "sk-1"}}}
        override = {"providers": {"deepseek": {"api_key": "sk-2"}}}
        result = _deep_merge(base, override)
        assert "openai" in result["providers"]
        assert "deepseek" in result["providers"]

    def test_providers_override_same_key(self):
        base = {"providers": {"openai": {"api_key": "sk-old"}}}
        override = {"providers": {"openai": {"api_key": "sk-new"}}}
        result = _deep_merge(base, override)
        assert result["providers"]["openai"]["api_key"] == "sk-new"


# ── load_config ────────────────────────────────────────────

class TestLoadConfig:
    def test_load_from_explicit_path(self, tmp_path):
        cfg_data = {
            "llm": {"api_key": "sk-test-12345", "model": "gpt-4o"},
            "providers": {
                "deepseek": {
                    "base_url": "https://api.deepseek.com/v1",
                    "api_key": "sk-deepseek-test",
                    "model": "deepseek-chat",
                    "max_tokens": 64000,
                }
            },
            "orchestrator": {"main_provider": "deepseek"},
        }
        cfg_file = tmp_path / "test_config.yaml"
        cfg_file.write_text(yaml.safe_dump(cfg_data), encoding="utf-8")

        cfg = load_config(str(cfg_file))
        assert cfg.llm.model == "gpt-4o"
        assert "deepseek" in cfg.providers
        assert cfg.providers["deepseek"].model == "deepseek-chat"
        assert cfg.providers["deepseek"].max_tokens == 64000
        assert cfg.orchestrator.main_provider == "deepseek"

    def test_memory_compress_settings(self, tmp_path):
        cfg_data = {
            "memory": {
                "context_max_messages": 30,
                "context_compress_threshold": 32000,
            }
        }
        cfg_file = tmp_path / "test_config.yaml"
        cfg_file.write_text(yaml.safe_dump(cfg_data), encoding="utf-8")

        cfg = load_config(str(cfg_file))
        assert cfg.memory.context_max_messages == 30
        assert cfg.memory.context_compress_threshold == 32000

    def test_env_override_llm(self, tmp_path, monkeypatch):
        monkeypatch.setenv("LLCODE_LLM_API_KEY", "sk-env-key-12345")
        monkeypatch.setenv("LLCODE_LLM_MODEL", "gpt-4-turbo")
        cfg_data = {"llm": {"api_key": "sk-file-key", "model": "gpt-4o"}}
        cfg_file = tmp_path / "test_config.yaml"
        cfg_file.write_text(yaml.safe_dump(cfg_data), encoding="utf-8")

        cfg = load_config(str(cfg_file))
        assert cfg.llm.api_key == "sk-env-key-12345"
        assert cfg.llm.model == "gpt-4-turbo"


# ── save_provider_to_config ────────────────────────────────

class TestSaveProviderToConfig:
    def test_save_new_provider(self, tmp_path):
        cfg_file = tmp_path / "local.yaml"
        cfg_file.write_text("llm:\n  api_key: sk-old\n", encoding="utf-8")

        provider = LLMProvider(
            name="deepseek",
            base_url="https://api.deepseek.com/v1",
            api_key="sk-deepseek-12345",
            model="deepseek-chat",
            max_tokens=64000,
        )
        result_path = save_provider_to_config(provider, str(cfg_file))

        saved = yaml.safe_load(cfg_file.read_text(encoding="utf-8"))
        assert "providers" in saved
        assert saved["providers"]["deepseek"]["api_key"] == "sk-deepseek-12345"
        assert saved["providers"]["deepseek"]["model"] == "deepseek-chat"
        # 旧字段保留
        assert saved["llm"]["api_key"] == "sk-old"

    def test_save_overwrites_existing_provider(self, tmp_path):
        cfg_data = {
            "providers": {
                "deepseek": {"api_key": "sk-old", "model": "old-model"}
            }
        }
        cfg_file = tmp_path / "local.yaml"
        cfg_file.write_text(yaml.safe_dump(cfg_data), encoding="utf-8")

        provider = LLMProvider(
            name="deepseek",
            api_key="sk-new-key",
            model="deepseek-v3",
        )
        save_provider_to_config(provider, str(cfg_file))

        saved = yaml.safe_load(cfg_file.read_text(encoding="utf-8"))
        assert saved["providers"]["deepseek"]["api_key"] == "sk-new-key"
        assert saved["providers"]["deepseek"]["model"] == "deepseek-v3"

    def test_save_to_nonexistent_file(self, tmp_path):
        cfg_file = tmp_path / "new_config.yaml"
        assert not cfg_file.exists()

        provider = LLMProvider(name="openai", api_key="sk-test-key-12345")
        save_provider_to_config(provider, str(cfg_file))

        saved = yaml.safe_load(cfg_file.read_text(encoding="utf-8"))
        assert saved["providers"]["openai"]["api_key"] == "sk-test-key-12345"


# ── CLI parser integration ─────────────────────────────────

class TestCLIParserModels:
    def test_models_list(self):
        from llcode.cli import build_parser
        parser = build_parser()
        args = parser.parse_args(["models", "list"])
        assert args.command == "models"
        assert args.models_command == "list"

    def test_models_add(self):
        from llcode.cli import build_parser
        parser = build_parser()
        args = parser.parse_args(["models", "add", "deepseek", "--api-key", "sk-123"])
        assert args.command == "models"
        assert args.models_command == "add"
        assert args.name == "deepseek"
        assert args.api_key == "sk-123"

    def test_models_test(self):
        from llcode.cli import build_parser
        parser = build_parser()
        args = parser.parse_args(["models", "test", "deepseek"])
        assert args.command == "models"
        assert args.models_command == "test"
        assert args.name == "deepseek"

    def test_start_command(self):
        from llcode.cli import build_parser
        parser = build_parser()
        args = parser.parse_args(["start"])
        assert args.command == "start"

    def test_stop_command(self):
        from llcode.cli import build_parser
        parser = build_parser()
        args = parser.parse_args(["stop"])
        assert args.command == "stop"

    def test_status_command(self):
        from llcode.cli import build_parser
        parser = build_parser()
        args = parser.parse_args(["status"])
        assert args.command == "status"

def test_ui_aliases_to_start():
    """ui 命令已被重新添加。"""
    from llcode.cli import build_parser
    parser = build_parser()
    args = parser.parse_args(["ui"])
    assert args.command == "ui"


def test_init_uses_example_config_template(tmp_path):
    from llcode.cli import cmd_init
    from argparse import Namespace

    target = tmp_path / "local.yaml"
    code = cmd_init(Namespace(path=str(target), force=False))

    assert code == 0
    generated = yaml.safe_load(target.read_text(encoding="utf-8"))
    example = _load_yaml(CONFIG_DIR / "config.example.yaml")
    assert generated["agents"]["codex"]["command"] == example["agents"]["codex"]["command"]
    assert generated["orchestrator"]["planning_mode"] == example["orchestrator"]["planning_mode"]
    assert "reasoning_effort" in generated["orchestrator"]
