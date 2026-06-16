"""配置加载。

优先级: 环境变量 > config/local.yaml > config/config.example.yaml 默认值。
local.yaml 不入 git, 用来放 secrets。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = PROJECT_ROOT / "config"


@dataclass
class LLMConfig:
    api_key: str = ""
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"


@dataclass
class AgentCommandConfig:
    command: str = ""
    timeout: int = 300
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class MemoryConfig:
    root: str = "./data/memory"
    recall_top_k: int = 8


@dataclass
class OrchestratorConfig:
    max_concurrency: int = 3
    default_mode: str = "auto"  # auto | manual


@dataclass
class Config:
    llm: LLMConfig = field(default_factory=LLMConfig)
    agents: dict[str, AgentCommandConfig] = field(default_factory=dict)
    memory: MemoryConfig = field(default_factory=MemoryConfig)
    orchestrator: OrchestratorConfig = field(default_factory=OrchestratorConfig)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def memory_root_path(self) -> Path:
        p = Path(self.memory.root)
        if not p.is_absolute():
            p = PROJECT_ROOT / p
        return p


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return data if isinstance(data, dict) else {}


def load_config(explicit_path: str | None = None) -> Config:
    """加载配置。explicit_path 指定时只读它; 否则 local.yaml 覆盖 example。"""
    if explicit_path:
        merged = _load_yaml(Path(explicit_path))
    else:
        base = _load_yaml(CONFIG_DIR / "config.example.yaml")
        local = _load_yaml(CONFIG_DIR / "local.yaml")
        merged = {**base, **local}  # local 顶层覆盖

    cfg = Config(raw=merged)

    llm = merged.get("llm", {})
    cfg.llm = LLMConfig(
        api_key=os.environ.get("LLCODE_LLM_API_KEY", llm.get("api_key", "")),
        base_url=os.environ.get("LLCODE_LLM_BASE_URL", llm.get("base_url", cfg.llm.base_url)),
        model=os.environ.get("LLCODE_LLM_MODEL", llm.get("model", cfg.llm.model)),
    )

    for name, ac in (merged.get("agents") or {}).items():
        if not isinstance(ac, dict):
            continue
        extra = {k: v for k, v in ac.items() if k not in ("command", "timeout")}
        cfg.agents[name] = AgentCommandConfig(
            command=ac.get("command", ""),
            timeout=int(ac.get("timeout", 300)),
            extra=extra,
        )

    mem = merged.get("memory", {})
    cfg.memory = MemoryConfig(
        root=mem.get("root", cfg.memory.root),
        recall_top_k=int(mem.get("recall_top_k", cfg.memory.recall_top_k)),
    )

    orch = merged.get("orchestrator", {})
    cfg.orchestrator = OrchestratorConfig(
        max_concurrency=int(orch.get("max_concurrency", cfg.orchestrator.max_concurrency)),
        default_mode=orch.get("default_mode", cfg.orchestrator.default_mode),
    )

    return cfg
