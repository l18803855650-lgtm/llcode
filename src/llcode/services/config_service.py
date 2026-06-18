"""Configuration service facade."""
from __future__ import annotations

from typing import Any

from llcode.config import Config, load_config, set_orchestrator_setting


class ConfigService:
    ALLOWED_VALUES = {
        "main_backend": {"auto", "llm", "codex"},
        "default_mode": {"auto", "manual"},
        "planning_mode": {"refine", "raw"},
        "approval_mode": {"auto", "on_write", "always"},
        "reasoning_effort": {"", "minimal", "low", "medium", "high"},
    }

    def __init__(self, *, config_path: str | None = None, config: Config | None = None):
        self.config_path = config_path
        self.config = config or load_config(config_path)

    def reload(self) -> Config:
        self.config = load_config(self.config_path)
        return self.config

    def settings(self) -> dict[str, Any]:
        o = self.config.orchestrator
        return {
            "main_backend": o.main_backend,
            "main_local_agent": o.main_local_agent,
            "default_mode": o.default_mode,
            "planning_mode": o.planning_mode,
            "approval_mode": o.approval_mode,
            "max_concurrency": o.max_concurrency,
            "main_provider": o.main_provider,
            "reasoning_effort": o.reasoning_effort,
        }

    def set_settings(self, data: dict[str, Any]) -> dict[str, Any]:
        changed: dict[str, Any] = {}
        for key in (
            "main_backend",
            "main_local_agent",
            "default_mode",
            "planning_mode",
            "approval_mode",
            "max_concurrency",
            "main_provider",
            "reasoning_effort",
        ):
            if key not in data:
                continue
            val = self._validate_setting(key, data[key])
            set_orchestrator_setting(key, val, self.config_path)
            changed[key] = val
        if changed:
            self.reload()
        return changed

    def _validate_setting(self, key: str, value: Any) -> Any:
        if key == "max_concurrency":
            val = int(value)
            if val < 1 or val > 16:
                raise ValueError("max_concurrency 必须在 1 到 16 之间")
            return val
        val = str(value or "").strip()
        allowed = self.ALLOWED_VALUES.get(key)
        if allowed is not None and val not in allowed:
            raise ValueError(f"{key} 不支持取值: {val}")
        return val
