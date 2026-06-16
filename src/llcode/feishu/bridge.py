"""Feishu channel bridge for LLCode."""
from __future__ import annotations

import asyncio
import datetime as dt
import inspect
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from ..agents import detect_all, save_detection
from ..config import Config, is_real_llm_api_key
from ..memory import MemoryStore
from ..orchestrator import MainAgent
from .state import FeishuLocalState, load_feishu_state, save_feishu_state


@dataclass
class FeishuBridgeStatus:
    available: bool
    running: bool
    configured: bool
    reply_ready: bool
    connected: bool
    reply_backend: str = ""
    reply_detail: str = ""
    last_error: str = ""
    last_event_at: str = ""
    event_count: int = 0


def _now_iso() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def _truncate(text: str, limit: int = 3600) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[: limit - 80] + f"\n\n...[truncated {len(text) - limit + 80} chars]"


class FeishuBridge:
    """Owns one Feishu long-connection channel and routes messages to LLCode."""

    def __init__(
        self,
        config: Config,
        *,
        state_path: Path,
        memory_factory: Callable[[str], MemoryStore],
        detection_path: Path,
    ) -> None:
        self.config = config
        self.state_path = state_path
        self.memory_factory = memory_factory
        self.detection_path = detection_path
        self._channel: Any = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._running = False

    @property
    def configured(self) -> bool:
        return bool(self.config.feishu.app_id and self.config.feishu.app_secret)

    def status(self) -> FeishuBridgeStatus:
        st = load_feishu_state(self.state_path)
        reply_ready, reply_backend, reply_detail = self._reply_backend_status()
        return FeishuBridgeStatus(
            available=self._sdk_available(),
            running=self._running,
            configured=self.configured,
            reply_ready=reply_ready,
            reply_backend=reply_backend,
            reply_detail=reply_detail,
            connected=st.connected,
            last_error=st.last_error,
            last_event_at=st.last_event_at,
            event_count=len(st.events),
        )

    def _reply_backend_status(self) -> tuple[bool, str, str]:
        requested = (self.config.orchestrator.main_backend or "auto").lower()
        if requested in ("auto", "llm") and is_real_llm_api_key(self.config.llm.api_key):
            return True, "llm", self.config.llm.model
        if requested in ("auto", "codex"):
            detected = detect_all()
            local = self.config.orchestrator.main_local_agent or "codex"
            info = detected.get(local)
            if info and info.found and info.non_interactive_ok and info.status in ("ready", "warning"):
                return True, local, info.version or info.path
            if requested == "codex":
                return False, local, "local agent is not available as a non-interactive CLI"
        return False, requested, "no configured LLM key and no local Codex fallback"

    def start(self) -> FeishuBridgeStatus:
        with self._lock:
            if self._running:
                return self.status()
            if not self._sdk_available():
                self._record("failed", "lark-oapi is not installed. Run: pip install -e .[ui]")
                return self.status()
            if not self.configured:
                self._record("failed", "Feishu app_id/app_secret is not configured")
                return self.status()
            self._running = True
            self._thread = threading.Thread(target=self._run_background, name="llcode-feishu", daemon=True)
            self._thread.start()
            self._record("started", "Feishu bridge starting")
            return self.status()

    def stop(self) -> FeishuBridgeStatus:
        with self._lock:
            self._running = False
            ch = self._channel
            self._channel = None
        if ch is not None:
            try:
                ch.stop()
            except Exception as e:  # noqa: BLE001
                self._record("failed", f"stop failed: {e}")
        st = load_feishu_state(self.state_path)
        st.connected = False
        save_feishu_state(self.state_path, st)
        self._record("stopped", "Feishu bridge stopped")
        return self.status()

    def _run_background(self) -> None:
        try:
            from lark_oapi.channel import FeishuChannel
            from lark_oapi.core.enum import LogLevel

            channel = FeishuChannel(
                app_id=self.config.feishu.app_id,
                app_secret=self.config.feishu.app_secret,
                encrypt_key=self.config.feishu.encrypt_key or None,
                verification_token=self.config.feishu.verification_token or None,
                domain=self.config.feishu.domain,
                transport="ws",
                log_level=LogLevel.INFO,
            )
            channel.on("message", self._on_message)
            channel.on("error", lambda err: self._record("failed", f"channel error: {err}"))
            channel.on("reconnecting", lambda: self._record("started", "Feishu reconnecting"))
            channel.on("reconnected", lambda: self._record("completed", "Feishu reconnected"))
            with self._lock:
                self._channel = channel
            self._mark_connected(True)
            self._record("completed", "Feishu long connection started")
            channel.start()
        except Exception as e:  # noqa: BLE001
            self._record("failed", f"Feishu bridge crashed: {e}")
            self._mark_connected(False, last_error=str(e))
        finally:
            with self._lock:
                self._running = False
                self._channel = None
            self._mark_connected(False)

    async def _on_message(self, inbound: Any) -> None:
        try:
            text = (getattr(inbound, "content_text", "") or "").strip()
            message_id = getattr(inbound, "id", "") or ""
            conversation = getattr(inbound, "conversation", None)
            chat_id = getattr(conversation, "chat_id", "") if conversation else ""
            if not text:
                self._record("skipped", "ignored non-text Feishu message", message_id=message_id, chat_id=chat_id)
                return
            self._record("started", text, message_id=message_id, chat_id=chat_id)
            reply = await asyncio.to_thread(self._handle_text, text)
            self._record("completed", reply[:500], message_id=message_id, chat_id=chat_id)
            if self.config.feishu.auto_reply and self._channel and chat_id:
                await self._send_reply(chat_id, message_id, reply)
        except Exception as e:  # noqa: BLE001
            self._record("failed", f"message handling failed: {e}")

    def _handle_text(self, text: str) -> str:
        memory = self.memory_factory(self.config.feishu.project or "llcode")
        detected = detect_all()
        save_detection(detected, self.detection_path)
        if self.config.feishu.mode in ("plan", "build"):
            return (
                "收到。当前 UI/飞书通道先默认走主 Agent chat；"
                f"你发来的任务是: {text}"
            )
        try:
            agent = MainAgent(self.config, memory, detected)
        except Exception as e:  # noqa: BLE001
            memory.add_episodic(
                project=memory.core.current_project,
                user_message=text,
                agents=["feishu"],
                action="Feishu message received",
                result=f"MainAgent unavailable: {e}",
                success=False,
            )
            return f"LLCode 收到了，但主 Agent 还没准备好: {e}"
        result = agent.chat(text)
        return _truncate(result.reply_text or "(LLCode 没有生成回复)")

    async def _send_reply(self, chat_id: str, message_id: str, reply: str) -> None:
        try:
            opts = {"reply_to": message_id} if message_id else None
            result = self._channel.send(chat_id, {"text": reply}, opts=opts)
            if inspect.isawaitable(result):
                result = await result
            success = True
            error = None
            if isinstance(result, dict):
                success = bool(result.get("success", True))
                error = result.get("error")
            elif hasattr(result, "success"):
                success = bool(getattr(result, "success"))
                error = getattr(result, "error", None)
            if not success:
                parts = ["reply send failed"]
                if error is not None:
                    code = getattr(getattr(error, "code", None), "value", getattr(error, "code", ""))
                    raw_code = getattr(error, "raw_code", None)
                    hint = getattr(error, "hint", "") or getattr(error, "message", "")
                    if code:
                        parts.append(f"code={code}")
                    if raw_code is not None:
                        parts.append(f"raw={raw_code}")
                    if hint:
                        parts.append(hint)
                self._record("failed", "; ".join(parts), message_id=message_id, chat_id=chat_id)
                return
            self._record("output", "reply sent", message_id=message_id, chat_id=chat_id)
        except Exception as e:  # noqa: BLE001
            self._record("failed", f"reply failed: {e}", message_id=message_id, chat_id=chat_id)

    def _record(self, event_type: str, message: str, **extra: Any) -> None:
        st = load_feishu_state(self.state_path)
        st.last_event_at = _now_iso()
        st.last_message = message
        if event_type == "failed":
            st.last_error = message
        event = {"type": event_type, "timestamp": st.last_event_at, "message": message}
        event.update(extra)
        st.events.append(event)
        if len(st.events) > 100:
            st.events = st.events[-100:]
        save_feishu_state(self.state_path, st)

    def _mark_connected(self, value: bool, *, last_error: str = "") -> None:
        st = load_feishu_state(self.state_path)
        st.connected = value
        if last_error:
            st.last_error = last_error
        save_feishu_state(self.state_path, st)

    @staticmethod
    def _sdk_available() -> bool:
        try:
            import lark_oapi.channel  # noqa: F401

            return True
        except Exception:
            return False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self.status())
