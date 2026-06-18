"""Agent detection/profile facade."""
from __future__ import annotations

from llcode.agents import AgentInfo, apply_custom_agents, available_profiles
from llcode.agents.detection_cache import get_cached_detection, invalidate_cache
from llcode.agents.runner import AgentAdapter, adapter_for
from llcode.config import Config


class AgentRegistryService:
    """Caches and exposes runnable local agent metadata."""

    def __init__(self, config: Config):
        self.config = config
        self.detected: dict[str, AgentInfo] = {}
        self.refresh(force=True)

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
