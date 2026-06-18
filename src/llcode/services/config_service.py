"""Configuration service facade."""
from __future__ import annotations

from typing import Any

from llcode.config import Config, load_config, set_orchestrator_setting


class ConfigService:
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

    def set_settings(self, data: dict[str, Any]) -> None:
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
            val = int(data[key]) if key == "max_concurrency" else data[key]
            set_orchestrator_setting(key, val, self.config_path)
