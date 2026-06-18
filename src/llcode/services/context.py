"""Application context holding service instances for UI/API layers."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from llcode.config import Config, PROJECT_ROOT, load_config
from llcode.memory import MemoryStore
from llcode.session import SessionStore

from .agent_registry import AgentRegistryService
from .conversation import ConversationService
from .memory import MemoryService
from .provider import ProviderService
from .usage import UsageService


@dataclass
class AppContext:
    config_path: str | None = None
    config: Config | None = None
    memory: MemoryStore | None = None
    session_store: SessionStore | None = None
    agents: AgentRegistryService | None = None

    def reload(self) -> None:
        self.config = load_config(self.config_path)
        self.memory = MemoryStore(self.config.memory_root_path)
        self.session_store = SessionStore(Path(PROJECT_ROOT) / "data" / "sessions.db")
        self.agents = AgentRegistryService(self.config)

    @property
    def provider_service(self) -> ProviderService:
        assert self.config is not None
        return ProviderService(self.config, config_path=self.config_path)

    @property
    def memory_service(self) -> MemoryService:
        assert self.memory is not None
        return MemoryService(self.memory)

    @property
    def conversation_service(self) -> ConversationService:
        assert self.session_store is not None
        return ConversationService(self.session_store)

    @property
    def usage_service(self) -> UsageService:
        return UsageService()
