"""配置加载。

优先级: 环境变量 > config/local.yaml > config/config.example.yaml 默认值。
local.yaml 不入 git, 用来放 secrets。

v0.3 新增: 多 LLM 提供商支持。每个提供商有 name/base_url/api_key/model/max_tokens。
主 Agent 选择哪个提供商由 orchestrator.main_provider 决定。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = PROJECT_ROOT / "config"


# ── 单个 LLM 提供商 ──────────────────────────────────────

@dataclass
class LLMProvider:
    """一个 LLM 提供商的配置。"""
    name: str = "default"
    base_url: str = "https://api.openai.com/v1"
    api_key: str = ""
    model: str = "gpt-4o-mini"
    max_tokens: int = 128000  # 上下文窗口大小
    # 连接测试结果 (不持久化)
    _connected: bool | None = None
    _test_error: str = ""

    @property
    def is_real_key(self) -> bool:
        return is_real_llm_api_key(self.api_key)


# ── 旧式单 LLM 配置 (向后兼容) ──────────────────────────

@dataclass
class LLMConfig:
    api_key: str = ""
    base_url: str = "https://api.openai.com/v1"
    model: str = "gpt-4o-mini"


# ── 子 Agent 命令配置 ────────────────────────────────────

@dataclass
class AgentCommandConfig:
    command: str = ""
    timeout: int = 300
    cwd: str = ""
    env: dict[str, str] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)


# ── 记忆配置 ──────────────────────────────────────────────

@dataclass
class MemoryConfig:
    root: str = "./data/memory"
    recall_top_k: int = 8
    # v0.3: 压缩阈值
    context_max_messages: int = 20  # 对话历史最大条数 (超过则压缩)
    context_compress_threshold: int = 16000  # token 数阈值 (超过则压缩)


# ── 编排配置 ──────────────────────────────────────────────

@dataclass
class OrchestratorConfig:
    max_concurrency: int = 3
    default_mode: str = "auto"  # auto | manual
    main_backend: str = "auto"  # auto | llm | codex
    main_local_agent: str = "codex"
    # v0.3: 指定用哪个提供商 (空=第一个有真实key的)
    main_provider: str = ""  # e.g. "deepseek", "openai", "zhipu"
    # v0.4: 任务拆解优化模式 (refine=两阶段优化, raw=不优化直接执行)
    planning_mode: str = "refine"  # refine | raw
    # v0.5: 权限审批模式 (auto=读放行写审批 | on_write=修改就审批 | always=步步审批)
    approval_mode: str = "auto"  # auto | on_write | always
    # v0.6: 思考强度 (空=不传; 支持 minimal | low | medium | high, 仅部分模型生效)
    reasoning_effort: str = ""


# ── 运行时配置 ────────────────────────────────────────────

@dataclass
class RuntimeConfig:
    runs_root: str = "./data/runs"
    project_root: str = "./data/memory/projects"


# ── 飞书配置 ──────────────────────────────────────────────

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


# ── UI 配置 ───────────────────────────────────────────────

@dataclass
class UiConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    open_browser: bool = True
    auth_token: str = ""
    csrf_enabled: bool = True


# ── 顶层配置 ──────────────────────────────────────────────

@dataclass
class Config:
    llm: LLMConfig = field(default_factory=LLMConfig)
    providers: dict[str, LLMProvider] = field(default_factory=dict)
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

    def active_provider(self) -> LLMProvider | None:
        """返回当前应该使用的 LLM 提供商。

        逻辑:
        1. orchestrator.main_provider 指定了 → 用它
        2. 否则 → 找第一个有真实 api_key 的提供商
        3. 都没有 → 返回 None (走本地 codex 兜底)
        """
        name = self.orchestrator.main_provider
        if name and name in self.providers:
            p = self.providers[name]
            if p.is_real_key:
                return p
        # 未指定 → 按顺序找第一个有真实 key 的
        for p in self.providers.values():
            if p.is_real_key:
                return p
        # 旧式 llm 字段兜底
        if is_real_llm_api_key(self.llm.api_key):
            return LLMProvider(
                name="default",
                base_url=self.llm.base_url,
                api_key=self.llm.api_key,
                model=self.llm.model,
            )
        return None


# ── YAML 加载 ──────────────────────────────────────────────

def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return data if isinstance(data, dict) else {}


def reasoning_levels_for(model: str) -> list[str]:
    """返回某个模型支持的思考强度等级 (空列表=不支持 reasoning_effort, 只用默认)。

    不同提供商/模型差异很大, 这里按模型名做合理映射:
    - GPT-5 系列: minimal/low/medium/high
    - OpenAI o 系列 (o1/o3/o4): low/medium/high
    - GLM 思考型 (glm-4.6 / glm-z / glm-5 thinking): low/medium/high
    - DeepSeek-Reasoner / R1、QwQ 等: 始终思考, 无强度档 → []
    - 其它: []
    """
    import re as _re
    m = (model or "").lower()
    if "gpt-5" in m or "gpt5" in m:
        return ["minimal", "low", "medium", "high"]
    if _re.match(r"^o[1345](\b|[-_])", m) or "-o3" in m or "-o1" in m or "o4-mini" in m:
        return ["low", "medium", "high"]
    if any(k in m for k in ["glm-4.6", "glm-z", "glm-5", "glm-4.5"]):
        return ["low", "medium", "high"]
    if any(k in m for k in ["deepseek-reasoner", "deepseek-r1", "qwq", "qwen3-thinking"]):
        return []  # 始终思考, 无强度档
    return []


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
        # 深合并: local 的 providers 列表追加到 base 的
        merged = _deep_merge(base, local)

    cfg = Config(raw=merged)

    # ── 旧式 llm 字段 (向后兼容) ──
    llm = merged.get("llm", {})
    cfg.llm = LLMConfig(
        api_key=os.environ.get("LLCODE_LLM_API_KEY", llm.get("api_key", "")),
        base_url=os.environ.get("LLCODE_LLM_BASE_URL", llm.get("base_url", cfg.llm.base_url)),
        model=os.environ.get("LLCODE_LLM_MODEL", llm.get("model", cfg.llm.model)),
    )

    # ── 新式 providers 字段 ──
    providers_raw = merged.get("providers") or {}
    for name, pdata in providers_raw.items():
        if not isinstance(pdata, dict):
            continue
        cfg.providers[name] = LLMProvider(
            name=name,
            base_url=pdata.get("base_url", "https://api.openai.com/v1"),
            api_key=pdata.get("api_key", ""),
            model=pdata.get("model", "gpt-4o-mini"),
            max_tokens=int(pdata.get("max_tokens", pdata.get("context_length", 128000))),
        )

    # ── Agent 命令 ──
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

    # ── 记忆 ──
    mem = merged.get("memory", {})
    cfg.memory = MemoryConfig(
        root=mem.get("root", cfg.memory.root),
        recall_top_k=int(mem.get("recall_top_k", cfg.memory.recall_top_k)),
        context_max_messages=int(mem.get("context_max_messages", cfg.memory.context_max_messages)),
        context_compress_threshold=int(mem.get("context_compress_threshold", cfg.memory.context_compress_threshold)),
    )

    # ── 编排 ──
    orch = merged.get("orchestrator", {})
    cfg.orchestrator = OrchestratorConfig(
        max_concurrency=int(orch.get("max_concurrency", cfg.orchestrator.max_concurrency)),
        default_mode=orch.get("default_mode", cfg.orchestrator.default_mode),
        main_backend=orch.get("main_backend", cfg.orchestrator.main_backend),
        main_local_agent=orch.get("main_local_agent", cfg.orchestrator.main_local_agent),
        main_provider=orch.get("main_provider", cfg.orchestrator.main_provider),
        planning_mode=orch.get("planning_mode", cfg.orchestrator.planning_mode),
        approval_mode=orch.get("approval_mode", cfg.orchestrator.approval_mode),
        reasoning_effort=orch.get("reasoning_effort", cfg.orchestrator.reasoning_effort),
    )

    # ── 运行时 ──
    runtime = merged.get("runtime", {})
    cfg.runtime = RuntimeConfig(
        runs_root=runtime.get("runs_root", cfg.runtime.runs_root),
        project_root=runtime.get("project_root", cfg.runtime.project_root),
    )

    # ── 飞书 ──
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

    # ── UI ──
    ui = merged.get("ui", {})
    cfg.ui = UiConfig(
        host=ui.get("host", cfg.ui.host),
        port=int(ui.get("port", cfg.ui.port)),
        open_browser=bool(ui.get("open_browser", cfg.ui.open_browser)),
        auth_token=os.environ.get("LLCODE_UI_TOKEN", ui.get("auth_token", cfg.ui.auth_token)),
        csrf_enabled=bool(ui.get("csrf_enabled", cfg.ui.csrf_enabled)),
    )

    return cfg


def _deep_merge(base: dict, override: dict) -> dict:
    """深合并: override 的顶层 key 覆盖 base; providers 字段合并追加。"""
    result = dict(base)
    for key, val in override.items():
        if key == "providers" and isinstance(val, dict) and isinstance(result.get("providers"), dict):
            # providers: merge (override 覆盖同名, 新增新名)
            result["providers"] = {**result.get("providers", {}), **val}
        elif isinstance(val, dict) and isinstance(result.get(key), dict) and key != "providers":
            # 其他 dict: 递归合并
            result[key] = {**result[key], **val}
        else:
            result[key] = val
    return result


# ── LLM 连接测试 ──────────────────────────────────────────

def test_llm_connection(provider: LLMProvider) -> tuple[bool, str]:
    """测试 LLM 提供商连接。发送一个最小请求, 返回 (成功, 消息)。"""
    if not provider.is_real_key:
        return False, f"[{provider.name}] api_key 为空或占位符"

    try:
        from openai import OpenAI
        client = OpenAI(api_key=provider.api_key, base_url=provider.base_url)
        resp = client.chat.completions.create(
            model=provider.model,
            messages=[{"role": "user", "content": "ping"}],
            max_tokens=5,
            temperature=0,
        )
        text = resp.choices[0].message.content or ""
        return True, f"[{provider.name}] ✅ 连接成功 (model={provider.model}, reply={text[:50]})"
    except Exception as e:
        return False, f"[{provider.name}] ❌ 连接失败: {e}"


def _local_config_path(config_path: str | None = None) -> Path:
    target = Path(config_path) if config_path else CONFIG_DIR / "local.yaml"
    if not target.is_absolute():
        target = PROJECT_ROOT / target
    return target


def _write_local_config(data: dict[str, Any], target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def save_provider_to_config(provider: LLMProvider, config_path: str | None = None) -> Path:
    """把一个提供商写入 config/local.yaml (追加或覆盖)。"""
    target = _local_config_path(config_path)
    existing = _load_yaml(target)
    providers = existing.get("providers") or {}
    providers[provider.name] = {
        "base_url": provider.base_url,
        "api_key": provider.api_key,
        "model": provider.model,
        "max_tokens": provider.max_tokens,
    }
    existing["providers"] = providers
    _write_local_config(existing, target)
    return target


def remove_provider_from_config(name: str, config_path: str | None = None) -> Path:
    """从 config/local.yaml 删除一个提供商。"""
    target = _local_config_path(config_path)
    existing = _load_yaml(target)
    providers = existing.get("providers") or {}
    if name in providers:
        del providers[name]
        existing["providers"] = providers
    # 如果删除的是当前活跃提供商, 清空 main_provider
    orch = existing.get("orchestrator") or {}
    if orch.get("main_provider") == name:
        orch["main_provider"] = ""
        existing["orchestrator"] = orch
    _write_local_config(existing, target)
    return target


def set_orchestrator_setting(key: str, value: Any, config_path: str | None = None) -> Path:
    """更新 orchestrator 下的某个设置 (如 main_provider / approval_mode / main_backend)。"""
    allowed = {
        "main_provider", "main_backend", "main_local_agent",
        "default_mode", "planning_mode", "approval_mode", "max_concurrency",
        "reasoning_effort",
    }
    if key not in allowed:
        raise ValueError(f"unsupported orchestrator setting: {key}")
    target = _local_config_path(config_path)
    existing = _load_yaml(target)
    orch = existing.get("orchestrator") or {}
    orch[key] = value
    existing["orchestrator"] = orch
    _write_local_config(existing, target)
    return target


def add_agent_to_config(name: str, command: str, timeout: int = 300,
                        cwd: str = "", config_path: str | None = None) -> Path:
    """新增/更新一个自定义子 agent 的调用命令。"""
    target = _local_config_path(config_path)
    existing = _load_yaml(target)
    agents = existing.get("agents") or {}
    entry = agents.get(name) if isinstance(agents.get(name), dict) else {}
    entry["command"] = command
    entry["timeout"] = int(timeout)
    if cwd:
        entry["cwd"] = cwd
    agents[name] = entry
    existing["agents"] = agents
    _write_local_config(existing, target)
    return target


def remove_agent_from_config(name: str, config_path: str | None = None) -> Path:
    """删除一个自定义子 agent (仅删 local.yaml 中的条目)。"""
    target = _local_config_path(config_path)
    existing = _load_yaml(target)
    agents = existing.get("agents") or {}
    if name in agents:
        del agents[name]
        existing["agents"] = agents
        _write_local_config(existing, target)
    return target


def update_feishu_config(updates: dict[str, Any], config_path: str | None = None) -> Path:
    """更新 config/local.yaml 中的 feishu 字段 (合并写入)。"""
    allowed = {
        "app_id", "app_secret", "encrypt_key", "verification_token",
        "domain", "enabled", "auto_reply", "project", "mode", "scopes",
    }
    target = _local_config_path(config_path)
    existing = _load_yaml(target)
    feishu = existing.get("feishu") or {}
    for k, v in updates.items():
        if k in allowed:
            feishu[k] = v
    existing["feishu"] = feishu
    _write_local_config(existing, target)
    return target
