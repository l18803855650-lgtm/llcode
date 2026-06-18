"""Feishu channel bridge for LLCode.

v0.3: 支持图片/文件/音频/视频消息的接收与发送。
- 收到图片 → 下载到本地 → 告知主 Agent "收到图片: xxx.png"
- 收到文件 → 下载到本地 → 告知主 Agent "收到文件: xxx.pdf"
- 发送图片/文件 → 通过 upload_media 上传后 send
"""
from __future__ import annotations

import asyncio
import datetime as dt
import inspect
import logging
import os
import tempfile
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from ..agents import detect_all, save_detection
from ..agents.detection_cache import get_cached_detection
from ..config import Config, is_real_llm_api_key
from ..memory import MemoryStore
from ..orchestrator import MainAgent
from .state import FeishuLocalState, load_feishu_state, save_feishu_state

logger = logging.getLogger(__name__)

# 媒体文件下载目录
MEDIA_DOWNLOAD_DIR = "data/feishu_media"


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
    """Owns one Feishu long-connection channel and routes messages to LLCode.

    v0.3: 持久化 MainAgent — 守护进程模式下同一个 MainAgent 实例
    负责所有飞书消息, 保持对话历史不丢失。
    """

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
        # 媒体下载目录
        self._media_dir = Path(config.memory.root).parent / MEDIA_DOWNLOAD_DIR
        self._media_dir.mkdir(parents=True, exist_ok=True)
        # 持久化 MainAgent (守护进程模式下复用同一实例, 保持对话历史)
        self._agent: MainAgent | None = None
        self._agent_memory: MemoryStore | None = None
        self._shutdown = False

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
        if requested in ("auto", "llm"):
            provider = self.config.active_provider()
            if provider:
                return True, "llm", f"{provider.name}/{provider.model}"
        if requested in ("auto", "codex"):
            detected = get_cached_detection(ttl=30.0)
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
        self._shutdown = True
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
        """运行飞书长连接，带指数退避自动重连。"""
        import time
        retry_delay = 1.0  # 初始 1s
        max_delay = 60.0   # 最多 60s
        while not self._shutdown:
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
                retry_delay = 1.0  # 成功连接后重置退避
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
            # 指数退避重连
            if not self._shutdown:
                self._record("started", f"Feishu retrying in {retry_delay:.0f}s...")
                time.sleep(retry_delay)
                retry_delay = min(retry_delay * 2, max_delay)

    async def _on_message(self, inbound: Any) -> None:
        """处理收到的飞书消息 (文本/图片/文件/音频/视频)。"""
        try:
            message_id = getattr(inbound, "id", "") or ""
            conversation = getattr(inbound, "conversation", None)
            chat_id = getattr(conversation, "chat_id", "") if conversation else ""
            raw_type = getattr(inbound, "raw_content_type", "") or ""

            # ── 文本消息 ──
            text = (getattr(inbound, "content_text", "") or "").strip()
            if text and raw_type in ("text", ""):
                self._record("started", text, message_id=message_id, chat_id=chat_id)
                reply = await asyncio.to_thread(self._handle_text, text)
                self._record("completed", reply[:500], message_id=message_id, chat_id=chat_id)
                if self.config.feishu.auto_reply and self._channel and chat_id:
                    await self._send_reply(chat_id, message_id, reply)
                return

            # ── 图片/文件/音频/视频消息 ──
            media_info = await self._handle_media_message(inbound)
            if media_info:
                self._record(
                    "started",
                    f"收到{media_info['type']}: {media_info['file_name']}",
                    message_id=message_id,
                    chat_id=chat_id,
                )
                # 构建发给主 Agent 的描述
                prompt = media_info["prompt"]
                reply = await asyncio.to_thread(self._handle_text, prompt)
                self._record("completed", reply[:500], message_id=message_id, chat_id=chat_id)
                if self.config.feishu.auto_reply and self._channel and chat_id:
                    await self._send_reply(chat_id, message_id, reply)
                return

            # ── 无法识别的消息类型 ──
            self._record("skipped", f"ignored unsupported Feishu message type: {raw_type}", message_id=message_id, chat_id=chat_id)
        except Exception as e:  # noqa: BLE001
            self._record("failed", f"message handling failed: {e}")

    async def _handle_media_message(self, inbound: Any) -> dict[str, Any] | None:
        """处理非文本消息: 下载媒体文件, 返回描述信息。

        Returns:
            dict with keys: type, file_name, local_path, prompt
            or None if the message type is not supported.
        """
        content = getattr(inbound, "content", None)
        if content is None:
            return None

        from lark_oapi.channel.types import (
            ImageContent, FileContent, AudioContent, MediaContent,
        )

        media_type: str = ""
        file_key: str = ""
        file_name: str = ""

        if isinstance(content, ImageContent):
            media_type = "图片"
            file_key = content.image_key or ""
            file_name = f"{file_key}.png"
        elif isinstance(content, FileContent):
            media_type = "文件"
            file_key = content.file_key or ""
            file_name = content.file_name or f"{file_key}.bin"
        elif isinstance(content, AudioContent):
            media_type = "音频"
            file_key = content.file_key or ""
            file_name = f"{file_key}.ogg"
        elif isinstance(content, MediaContent):
            # MediaContent covers video
            media_type = "视频"
            file_key = content.file_key or ""
            file_name = content.file_name or f"{file_key}.mp4"
        else:
            return None

        if not file_key:
            return None

        # 下载媒体文件
        local_path = await self._download_media(file_key, file_name, media_type)

        # 构建给主 Agent 的 prompt
        if local_path:
            prompt = (
                f"用户通过飞书发送了一个{media_type}文件: {file_name}\n"
                f"文件已下载到: {local_path}\n"
                f"请确认收到并告知用户。"
            )
        else:
            prompt = (
                f"用户通过飞书发送了一个{media_type}文件: {file_name}\n"
                f"但下载失败。请告知用户。"
            )

        return {
            "type": media_type,
            "file_name": file_name,
            "local_path": str(local_path) if local_path else "",
            "prompt": prompt,
        }

    async def _download_media(self, file_key: str, file_name: str, media_type: str) -> Path | None:
        """从飞书下载媒体文件到本地。

        Args:
            file_key: 飞书文件 key
            file_name: 文件名
            media_type: 媒体类型 (图片/文件/音频/视频)

        Returns:
            本地文件路径, 或 None 表示下载失败
        """
        if not self._channel:
            logger.warning("无法下载媒体: 飞书通道未连接")
            return None

        local_path = self._media_dir / file_name
        # 避免文件名冲突
        if local_path.exists():
            stem = local_path.stem
            suffix = local_path.suffix
            import time
            local_path = self._media_dir / f"{stem}_{int(time.time())}{suffix}"

        try:
            result = self._channel.download_resource_to_file(file_key, str(local_path))
            if inspect.isawaitable(result):
                result = await result
            logger.info(f"飞书{media_type}已下载: {local_path}")
            return local_path
        except Exception as e:
            logger.warning(f"飞书{media_type}下载失败 ({file_key}): {e}")
            return None

    def simulate(self, text: str) -> str:
        """本地模拟一条飞书文本消息, 走和真实消息相同的主 Agent 链路 (不发回飞书)。"""
        text = (text or "").strip()
        if not text:
            return "(空消息)"
        self._record("started", f"[simulate] {text}")
        reply = self._handle_text(text)
        self._record("completed", f"[simulate] {reply[:300]}")
        return reply

    def _handle_text(self, text: str) -> str:
        """处理文本消息, 使用持久化 MainAgent 保持对话历史。"""
        # 获取或创建持久化 MainAgent
        agent = self._get_or_create_agent()
        if agent is None:
            return "LLCode 收到了，但主 Agent 还没准备好"

        result = agent.chat(text)
        return _truncate(result.reply_text or "(LLCode 没有生成回复)")

    def _get_or_create_agent(self) -> MainAgent | None:
        """获取或创建持久化 MainAgent。

        守护进程模式下, 同一个 MainAgent 实例处理所有消息,
        保持 self.history 不丢失, 支持上下文压缩。
        """
        if self._agent is not None:
            return self._agent

        memory = self._agent_memory or self.memory_factory(self.config.feishu.project or "llcode")
        self._agent_memory = memory
        detected = detect_all()
        save_detection(detected, self.detection_path)

        try:
            self._agent = MainAgent(self.config, memory, detected)
            return self._agent
        except Exception as e:  # noqa: BLE001
            memory.add_episodic(
                project=memory.core.current_project,
                user_message="",
                agents=["feishu"],
                action="MainAgent initialization",
                result=f"MainAgent unavailable: {e}",
                success=False,
            )
            logger.warning(f"MainAgent 初始化失败: {e}")
            return None

    async def _send_reply(self, chat_id: str, message_id: str, reply: str) -> None:
        """发送文本回复。"""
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

    async def send_image(self, chat_id: str, image_path: str, caption: str = "") -> bool:
        """发送图片到飞书聊天。

        Args:
            chat_id: 飞书聊天 ID
            image_path: 本地图片文件路径
            caption: 图片说明

        Returns:
            是否发送成功
        """
        return await self._send_media(chat_id, "image", image_path, caption=caption)

    async def send_file(self, chat_id: str, file_path: str, file_name: str = "") -> bool:
        """发送文件到飞书聊天。

        Args:
            chat_id: 飞书聊天 ID
            file_path: 本地文件路径
            file_name: 显示的文件名

        Returns:
            是否发送成功
        """
        return await self._send_media(chat_id, "file", file_path, file_name=file_name)

    async def _send_media(self, chat_id: str, kind: str, local_path: str, *, caption: str = "", file_name: str = "") -> bool:
        """发送媒体文件到飞书聊天。

        Args:
            chat_id: 飞书聊天 ID
            kind: "image" | "file" | "audio" | "video"
            local_path: 本地文件路径
            caption: 媒体说明
            file_name: 文件名 (仅 file 类型)

        Returns:
            是否发送成功
        """
        if not self._channel:
            logger.warning("无法发送媒体: 飞书通道未连接")
            return False

        path = Path(local_path)
        if not path.exists():
            logger.warning(f"无法发送媒体: 文件不存在 {local_path}")
            return False

        try:
            from lark_oapi.channel.types import (
                MediaSource, OutboundImage, OutboundFile,
            )

            # 上传媒体文件
            upload_result = self._channel.upload_media(kind, str(path))
            if inspect.isawaitable(upload_result):
                upload_result = await upload_result

            media_key = None
            if isinstance(upload_result, dict):
                media_key = upload_result.get("key") or upload_result.get("image_key") or upload_result.get("file_key")
            elif hasattr(upload_result, "key"):
                media_key = upload_result.key
            elif hasattr(upload_result, "image_key"):
                media_key = upload_result.image_key

            if not media_key:
                logger.warning(f"媒体上传失败: {upload_result}")
                return False

            # 构建发送内容
            source = MediaSource(kind="key", key=media_key)
            if kind == "image":
                outbound = OutboundImage(source=source, caption=caption or None)
            elif kind == "file":
                outbound = OutboundFile(source=source, file_name=file_name or path.name, caption=caption or None)
            else:
                # 其他类型用文本描述
                outbound = {"text": f"{kind} 文件已上传: {media_key}"}

            result = self._channel.send(chat_id, outbound)
            if inspect.isawaitable(result):
                result = await result

            success = True
            if isinstance(result, dict):
                success = bool(result.get("success", True))
            elif hasattr(result, "success"):
                success = bool(getattr(result, "success"))

            if success:
                self._record("output", f"sent {kind}: {path.name}", chat_id=chat_id)
            else:
                self._record("failed", f"send {kind} failed", chat_id=chat_id)
            return success

        except Exception as e:
            logger.warning(f"发送{kind}失败: {e}")
            self._record("failed", f"send {kind} failed: {e}", chat_id=chat_id)
            return False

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
