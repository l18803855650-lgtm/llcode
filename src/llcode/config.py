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
    cwd: str = ""
    env: dict[str, str] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class MemoryConfig:
    root: str = "./data/memory"
    recall_top_k: int = 8


@dataclass
class OrchestratorConfig:
    max_concurrency: int = 3
    default_mode: str = "auto"  # auto | manual
    main_backend: str = "auto"  # auto | llm | codex
    main_local_agent: str = "codex"


@dataclass
class RuntimeConfig:
    runs_root: str = "./data/runs"
    project_root: str = "./data/memory/projects"


@dataclass
class FeishuConfig:
    app_id: str = ""
    app_secret: str = ""
    encrypt_key: str = ""
    verification_token: str = ""
    domain: str = "https://open.feishu.cn"
    enabled: bool = False
    auto_reply: bool = True
    project: str = "llcode"
    mode: str = "chat"  # chat | plan | build
    scopes: list[str] = field(default_factory=list)


@dataclass
class UiConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    open_browser: bool = True


@dataclass
class Config:
    llm: LLMConfig = field(default_factory=LLMConfig)
    agents: dict[str, AgentCommandConfig] = field(default_factory=dict)
    memory: MemoryConfig = field(default_factory=MemoryConfig)
    orchestrator: OrchestratorConfig = field(default_factory=OrchestratorConfig)
    runtime: RuntimeConfig = field(default_factory=RuntimeConfig)
    feishu: FeishuConfig = field(default_factory=FeishuConfig)
    ui: UiConfig = field(default_factory=UiConfig)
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


def is_real_llm_api_key(value: str) -> bool:
    """Return True only for a configured, non-placeholder LLM key."""
    key = (value or "").strip()
    if not key:
        return False
    upper = key.upper()
    placeholders = (
        "SK-XXXXXXXXXXXXXXXXXXXXXXXX",
        "SK-REPLACE_WITH_YOUR_KEY",
        "REPLACE_WITH_YOUR_KEY",
    )
    if upper in placeholders:
        return False
    if "REPLACE" in upper or "XXXXXXXX" in upper:
        return False
    return True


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
        extra = {k: v for k, v in ac.items() if k not in ("command", "timeout", "cwd", "env")}
        cfg.agents[name] = AgentCommandConfig(
            command=ac.get("command", ""),
            timeout=int(ac.get("timeout", 300)),
            cwd=ac.get("cwd", ""),
            env=ac.get("env", {}) if isinstance(ac.get("env", {}), dict) else {},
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
        main_backend=orch.get("main_backend", cfg.orchestrator.main_backend),
        main_local_agent=orch.get("main_local_agent", cfg.orchestrator.main_local_agent),
    )

    runtime = merged.get("runtime", {})
    cfg.runtime = RuntimeConfig(
        runs_root=runtime.get("runs_root", cfg.runtime.runs_root),
        project_root=runtime.get("project_root", cfg.runtime.project_root),
    )

    feishu = merged.get("feishu", {})
    scopes = feishu.get("scopes", cfg.feishu.scopes)
    cfg.feishu = FeishuConfig(
        app_id=os.environ.get("LLCODE_FEISHU_APP_ID", feishu.get("app_id", cfg.feishu.app_id)),
        app_secret=os.environ.get("LLCODE_FEISHU_APP_SECRET", feishu.get("app_secret", cfg.feishu.app_secret)),
        encrypt_key=os.environ.get("LLCODE_FEISHU_ENCRYPT_KEY", feishu.get("encrypt_key", cfg.feishu.encrypt_key)),
        verification_token=os.environ.get(
            "LLCODE_FEISHU_VERIFICATION_TOKEN",
            feishu.get("verification_token", cfg.feishu.verification_token),
        ),
        domain=os.environ.get("LLCODE_FEISHU_DOMAIN", feishu.get("domain", cfg.feishu.domain)),
        enabled=bool(feishu.get("enabled", cfg.feishu.enabled)),
        auto_reply=bool(feishu.get("auto_reply", cfg.feishu.auto_reply)),
        project=feishu.get("project", cfg.feishu.project),
        mode=feishu.get("mode", cfg.feishu.mode),
        scopes=list(scopes) if isinstance(scopes, list) else [],
    )

    ui = merged.get("ui", {})
    cfg.ui = UiConfig(
        host=ui.get("host", cfg.ui.host),
        port=int(ui.get("port", cfg.ui.port)),
        open_browser=bool(ui.get("open_browser", cfg.ui.open_browser)),
    )

    return cfg
