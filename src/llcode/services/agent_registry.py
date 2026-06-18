"""Agent detection/profile facade."""
from __future__ import annotations

from llcode.agents import AgentInfo, apply_custom_agents, available_profiles
from llcode.agents.detection_cache import get_cached_detection, invalidate_cache
from llcode.agents.runner import AgentAdapter, adapter_for
from llcode.config import Config, add_agent_to_config, remove_agent_from_config


class AgentRegistryService:
    """Caches and exposes runnable local agent metadata."""

    def __init__(
        self,
        config: Config,
        *,
        detected: dict[str, AgentInfo] | None = None,
        refresh: bool = True,
        force: bool = True,
    ):
        self.config = config
        self.detected: dict[str, AgentInfo] = dict(detected or {})
        if detected is not None:
            self.detected = apply_custom_agents(self.detected, self.config.agents)
        elif refresh:
            self.refresh(force=force)

    def refresh(self, *, force: bool = False) -> dict[str, AgentInfo]:
        if force:
            invalidate_cache()
        detected = get_cached_detection(ttl=0 if force else 30.0)
        self.detected = apply_custom_agents(dict(detected), self.config.agents)
        return self.detected

    @property
    def profiles(self):
        return available_profiles(self.detected)

    def is_runnable(self, name: str) -> bool:
        info = self.detected.get(name)
        return bool(info and info.found and info.non_interactive_ok and info.status in ("ready", "warning"))

    def adapter_for(self, name: str) -> AgentAdapter:
        ac = self.config.agents.get(name)
        if ac:
            return adapter_for(
                name,
                command_template=ac.command or None,
                cwd=ac.cwd or None,
                timeout=ac.timeout,
                env=ac.env,
            )
        return adapter_for(name)

    def save_custom(self, data: dict, *, config_path: str | None = None) -> tuple[bool, str]:
        name = (data.get("name") or "").strip()
        command = (data.get("command") or "").strip()
        if not name or not command:
            return False, "需要 name 和 command（命令里用 {prompt} 占位）"
        if "{prompt}" not in command:
            command = command + " {prompt}"
        timeout = int(data.get("timeout") or 300)
        if timeout < 1:
            return False, "timeout 必须大于 0"
        add_agent_to_config(
            name,
            command,
            timeout,
            cwd=(data.get("cwd") or "").strip(),
            config_path=config_path,
        )
        return True, ""

    def remove_custom(self, name: str, *, config_path: str | None = None) -> None:
        remove_agent_from_config(name, config_path)
