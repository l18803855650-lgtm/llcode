"""API runtime state — replaces module-level globals in server.py."""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from llcode.agents.detection_cache import get_cached_detection
from llcode.config import PROJECT_ROOT, Config, load_config
from llcode.feishu import FeishuBridge
from llcode.memory import MemoryStore
from llcode.orchestrator import MainAgent
from llcode.services.context import AppContext
from llcode.session import SessionStore

if TYPE_CHECKING:
    from llcode.agents import AgentInfo

logger = logging.getLogger(__name__)

DATA_DIR = PROJECT_ROOT / "data"
FEISHU_STATE_PATH = DATA_DIR / "feishu_state.json"
DETECTION_PATH = DATA_DIR / "detection.json"


@dataclass
class AppRuntime:
    """Mutable application context shared by all API route modules."""

    config_path: str | None = None
    cfg: Config | None = None
    detected: dict[str, AgentInfo] | None = None
    memory: MemoryStore | None = None
    agent: MainAgent | None = None
    bridge: FeishuBridge | None = None
    context: AppContext | None = None
    _inited: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def ensure_initialized(self) -> None:
        if self._inited:
            return
        self.context = AppContext(config_path=self.config_path)
        self.context.reload()
        self.cfg = self.context.config
        self.detected = self.context.agents.detected if self.context.agents else get_cached_detection(ttl=0)
        self.memory = self.context.memory
        self._inited = True

    def build_agent(self) -> MainAgent | None:
        assert self.cfg is not None and self.detected is not None and self.memory is not None
        try:
            sess_store = SessionStore(DATA_DIR / "sessions.db")
            return MainAgent(self.cfg, self.memory, self.detected, session_store=sess_store)
        except Exception as e:  # noqa: BLE001
            logger.warning("MainAgent 初始化失败: %s", e)
            return None

    def build_bridge(self) -> FeishuBridge:
        assert self.cfg is not None and self.memory is not None
        return FeishuBridge(
            self.cfg,
            state_path=FEISHU_STATE_PATH,
            memory_factory=lambda _p: self.memory,  # type: ignore[return-value]
            detection_path=DETECTION_PATH,
        )

    def reload(self) -> None:
        """Hot-reload config and rebind the live agent."""
        self.ensure_initialized()
        assert self.cfg is not None
        if self.context is None:
            self.context = AppContext(config_path=self.config_path)
        self.context.config_path = self.config_path
        self.context.reload()
        self.cfg = self.context.config
        self.detected = self.context.agents.detected if self.context.agents else get_cached_detection(ttl=0)
        self.memory = self.context.memory
        if self.agent is not None:
            try:
                assert self.detected is not None
                self.agent.rebind(self.cfg, self.detected)
            except Exception as e:  # noqa: BLE001
                logger.warning("agent 重绑失败, 重建: %s", e)
                self.agent = self.build_agent()
        else:
            self.agent = self.build_agent()

    def get_bridge(self) -> FeishuBridge:
        if self.bridge is None:
            self.bridge = self.build_bridge()
        return self.bridge

    def session_store(self) -> SessionStore:
        if self.agent is not None and getattr(self.agent, "session_store", None):
            return self.agent.session_store
        return SessionStore(DATA_DIR / "sessions.db")

    @staticmethod
    def mask_key(key: str) -> str:
        key = key or ""
        if len(key) <= 8:
            return "****" if key else ""
        return key[:4] + "***" + key[-4:]
