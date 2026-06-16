"""Tests for Feishu bridge media handling (v0.3)."""
from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from llcode.config import Config, FeishuConfig
from llcode.feishu.bridge import FeishuBridge, MEDIA_DOWNLOAD_DIR
from llcode.feishu.state import FeishuLocalState, load_feishu_state, save_feishu_state


def _make_bridge(tmp_path: Path, **feishu_overrides) -> FeishuBridge:
    """Create a FeishuBridge with test config."""
    cfg = Config()
    cfg.feishu = FeishuConfig(
        app_id=feishu_overrides.get("app_id", "cli_test123"),
        app_secret=feishu_overrides.get("app_secret", "secret_test"),
    )
    cfg.memory.root = str(tmp_path / "memory")
    state_path = tmp_path / "feishu_state.json"
    detection_path = tmp_path / "detection.json"

    def memory_factory(project: str):
        from llcode.memory import MemoryStore
        root = Path(cfg.memory.root)
        root.mkdir(parents=True, exist_ok=True)
        return MemoryStore(root)

    return FeishuBridge(
        cfg,
        state_path=state_path,
        memory_factory=memory_factory,
        detection_path=detection_path,
    )


class TestFeishuBridgeMedia:
    def test_media_dir_created(self, tmp_path):
        """Media download directory should be created on init."""
        bridge = _make_bridge(tmp_path)
        assert bridge._media_dir.exists()

    @pytest.mark.asyncio
    async def test_handle_image_message(self, tmp_path):
        """Image message should be handled and downloaded."""
        bridge = _make_bridge(tmp_path)
        # Mock the channel
        mock_channel = MagicMock()
        mock_channel.download_resource_to_file = MagicMock(return_value=None)  # sync
        bridge._channel = mock_channel

        # Create a mock inbound message with ImageContent
        from lark_oapi.channel.types import ImageContent, InboundMessage, Conversation

        image_content = ImageContent(image_key="img_v3_test123")
        inbound = InboundMessage(
            id="msg_001",
            create_time=0,
            conversation=Conversation(chat_id="oc_test", chat_type="p2p"),
            sender=MagicMock(),
            content=image_content,
            raw_content_type="image",
            content_text="",
        )

        result = await bridge._handle_media_message(inbound)
        assert result is not None
        assert result["type"] == "图片"
        assert "img_v3_test123" in result["file_name"]
        assert "图片" in result["prompt"]

    @pytest.mark.asyncio
    async def test_handle_file_message(self, tmp_path):
        """File message should be handled with correct file name."""
        bridge = _make_bridge(tmp_path)
        mock_channel = MagicMock()
        bridge._channel = mock_channel

        from lark_oapi.channel.types import FileContent, InboundMessage, Conversation

        file_content = FileContent(file_key="file_v3_test456", file_name="report.pdf")
        inbound = InboundMessage(
            id="msg_002",
            create_time=0,
            conversation=Conversation(chat_id="oc_test", chat_type="p2p"),
            sender=MagicMock(),
            content=file_content,
            raw_content_type="file",
            content_text="",
        )

        result = await bridge._handle_media_message(inbound)
        assert result is not None
        assert result["type"] == "文件"
        assert result["file_name"] == "report.pdf"
        assert "report.pdf" in result["prompt"]

    @pytest.mark.asyncio
    async def test_handle_audio_message(self, tmp_path):
        """Audio message should be handled correctly."""
        bridge = _make_bridge(tmp_path)
        mock_channel = MagicMock()
        bridge._channel = mock_channel

        from lark_oapi.channel.types import AudioContent, InboundMessage, Conversation

        audio_content = AudioContent(file_key="audio_v3_test789", duration_ms=5000)
        inbound = InboundMessage(
            id="msg_003",
            create_time=0,
            conversation=Conversation(chat_id="oc_test", chat_type="p2p"),
            sender=MagicMock(),
            content=audio_content,
            raw_content_type="audio",
            content_text="",
        )

        result = await bridge._handle_media_message(inbound)
        assert result is not None
        assert result["type"] == "音频"

    @pytest.mark.asyncio
    async def test_handle_unknown_content_returns_none(self, tmp_path):
        """Unknown content types should return None."""
        bridge = _make_bridge(tmp_path)

        from lark_oapi.channel.types import InboundMessage, Conversation, TextContent

        text_content = TextContent(text="hello")
        inbound = InboundMessage(
            id="msg_004",
            create_time=0,
            conversation=Conversation(chat_id="oc_test", chat_type="p2p"),
            sender=MagicMock(),
            content=text_content,
            raw_content_type="text",
            content_text="hello",
        )

        result = await bridge._handle_media_message(inbound)
        assert result is None  # Text is not a media type

    @pytest.mark.asyncio
    async def test_download_media_success(self, tmp_path):
        """Successful media download should return local path."""
        bridge = _make_bridge(tmp_path)
        # Mock channel that creates the file
        test_file = bridge._media_dir / "test_image.png"

        mock_channel = MagicMock()

        def fake_download(key, path):
            Path(path).write_bytes(b"fake image data")
            return None

        mock_channel.download_resource_to_file = fake_download
        bridge._channel = mock_channel

        result = await bridge._download_media("img_v3_test", "test_image.png", "图片")
        assert result is not None
        assert result.exists()
        assert result.name.startswith("test_image")

    @pytest.mark.asyncio
    async def test_download_media_failure(self, tmp_path):
        """Failed media download should return None."""
        bridge = _make_bridge(tmp_path)
        mock_channel = MagicMock()
        mock_channel.download_resource_to_file = MagicMock(side_effect=Exception("download error"))
        bridge._channel = mock_channel

        result = await bridge._download_media("img_v3_test", "test_image.png", "图片")
        assert result is None

    @pytest.mark.asyncio
    async def test_download_media_no_channel(self, tmp_path):
        """No channel should return None."""
        bridge = _make_bridge(tmp_path)
        bridge._channel = None

        result = await bridge._download_media("img_v3_test", "test_image.png", "图片")
        assert result is None

    @pytest.mark.asyncio
    async def test_send_image_success(self, tmp_path):
        """Sending an image should upload and send."""
        bridge = _make_bridge(tmp_path)
        # Create a test image
        test_image = tmp_path / "test.png"
        test_image.write_bytes(b"fake png data")

        mock_channel = MagicMock()
        mock_channel.upload_media = MagicMock(return_value={"key": "img_v3_uploaded"})
        mock_channel.send = MagicMock(return_value={"success": True})
        bridge._channel = mock_channel

        result = await bridge.send_image("oc_test", str(test_image), caption="测试图片")
        assert result is True

    @pytest.mark.asyncio
    async def test_send_file_success(self, tmp_path):
        """Sending a file should upload and send."""
        bridge = _make_bridge(tmp_path)
        test_file = tmp_path / "report.pdf"
        test_file.write_bytes(b"fake pdf data")

        mock_channel = MagicMock()
        mock_channel.upload_media = MagicMock(return_value={"key": "file_v3_uploaded"})
        mock_channel.send = MagicMock(return_value={"success": True})
        bridge._channel = mock_channel

        result = await bridge.send_file("oc_test", str(test_file), file_name="report.pdf")
        assert result is True

    @pytest.mark.asyncio
    async def test_send_image_file_not_found(self, tmp_path):
        """Sending a non-existent file should return False."""
        bridge = _make_bridge(tmp_path)
        mock_channel = MagicMock()
        bridge._channel = mock_channel

        result = await bridge.send_image("oc_test", "/nonexistent/file.png")
        assert result is False

    @pytest.mark.asyncio
    async def test_send_image_no_channel(self, tmp_path):
        """Sending without channel should return False."""
        bridge = _make_bridge(tmp_path)
        bridge._channel = None
        test_image = tmp_path / "test.png"
        test_image.write_bytes(b"data")

        result = await bridge.send_image("oc_test", str(test_image))
        assert result is False


class TestFeishuBridgeStatus:
    def test_status_with_active_provider(self, tmp_path):
        """Status should reflect active provider when available."""
        from llcode.config import LLMProvider, OrchestratorConfig
        bridge = _make_bridge(tmp_path)
        bridge.config.providers["deepseek"] = LLMProvider(
            name="deepseek", api_key="sk-deepseek-real-key", model="deepseek-chat",
        )
        bridge.config.orchestrator = OrchestratorConfig()

        status = bridge.status()
        assert status.reply_ready is True
        assert status.reply_backend == "llm"
