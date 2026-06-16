"""Tests for context compression module."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from llcode.context_compress import (
    CompressResult,
    _format_messages_for_summary,
    _truncate_fallback,
    compress_history,
    count_tokens,
)


# ── count_tokens ───────────────────────────────────────────

class TestCountTokens:
    def test_empty_messages(self):
        assert count_tokens([]) == 0

    def test_simple_text(self):
        msgs = [{"role": "user", "content": "Hello world"}]
        tokens = count_tokens(msgs)
        assert tokens > 0
        # "Hello world" = 2 tokens + 4 overhead = 6
        assert tokens >= 6

    def test_multiple_messages(self):
        msgs = [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi there"},
        ]
        tokens = count_tokens(msgs)
        assert tokens > 0

    def test_nonstandard_model(self):
        """Non-standard model names should fall back to cl100k_base."""
        msgs = [{"role": "user", "content": "测试中文"}]
        tokens = count_tokens(msgs, model="deepseek-chat")
        assert tokens > 0

    def test_tool_calls(self):
        msgs = [
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "function": {
                            "name": "dispatch",
                            "arguments": '{"agent": "codex", "task": "test"}',
                        },
                    }
                ],
            }
        ]
        tokens = count_tokens(msgs)
        assert tokens > 0

    def test_multimodal_content(self):
        msgs = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Look at this image"},
                    {"type": "image_url", "image_url": {"url": "https://example.com/img.png"}},
                ],
            }
        ]
        tokens = count_tokens(msgs)
        assert tokens > 0


# ── _format_messages_for_summary ───────────────────────────

class TestFormatMessagesForSummary:
    def test_simple_messages(self):
        msgs = [
            {"role": "user", "content": "帮我写个函数"},
            {"role": "assistant", "content": "好的，什么函数？"},
        ]
        text = _format_messages_for_summary(msgs)
        assert "[user]" in text
        assert "[assistant]" in text
        assert "帮我写个函数" in text

    def test_long_message_truncated(self):
        long_content = "x" * 1000
        msgs = [{"role": "user", "content": long_content}]
        text = _format_messages_for_summary(msgs)
        assert len(text) < 1000
        assert "已截断" in text

    def test_tool_calls_included(self):
        msgs = [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"function": {"name": "dispatch", "arguments": "{}"}},
                ],
            }
        ]
        text = _format_messages_for_summary(msgs)
        assert "dispatch" in text

    def test_empty_content_skipped(self):
        msgs = [{"role": "user", "content": ""}]
        text = _format_messages_for_summary(msgs)
        # Empty content should be skipped
        assert text.strip() == "" or "[user]" not in text


# ── _truncate_fallback ─────────────────────────────────────

class TestTruncateFallback:
    def test_basic(self):
        msgs = [
            {"role": "user", "content": "Hello there"},
            {"role": "assistant", "content": "Hi"},
        ]
        text = _truncate_fallback(msgs)
        assert "对话摘要" in text
        assert "[user]" in text


# ── compress_history ───────────────────────────────────────

class TestCompressHistory:
    def _make_client(self, summary_text: str = "这是对话摘要。"):
        """Create a mock OpenAI client that returns a summary."""
        mock_resp = MagicMock()
        mock_resp.choices = [MagicMock()]
        mock_resp.choices[0].message.content = summary_text
        client = MagicMock()
        client.chat.completions.create.return_value = mock_resp
        return client

    def test_no_compress_below_threshold(self):
        """Short history should not be compressed."""
        client = self._make_client()
        msgs = [
            {"role": "user", "content": "Hi"},
            {"role": "assistant", "content": "Hello"},
        ]
        result = compress_history(
            msgs, client=client, model="gpt-4o",
            max_messages=20, threshold_tokens=100000,  # very high threshold
        )
        assert result.did_compress is False
        assert result.compressed_messages == msgs
        assert result.original_tokens == result.compressed_tokens

    def test_compress_triggers_when_over_threshold(self):
        """Long history should trigger compression."""
        client = self._make_client("用户要求写一个排序函数，已派 codex 执行。")
        # Create a long history
        msgs = []
        for i in range(30):
            msgs.append({"role": "user", "content": f"这是第 {i} 条用户消息，内容比较长 " * 20})
            msgs.append({"role": "assistant", "content": f"这是第 {i} 条回复 " * 20})

        result = compress_history(
            msgs, client=client, model="gpt-4o",
            max_messages=10, threshold_tokens=100,  # very low threshold to force compress
        )
        assert result.did_compress is True
        assert result.summary != ""
        # Compressed should have: 1 summary + 10 recent = 11
        assert len(result.compressed_messages) <= 11
        assert result.compressed_tokens < result.original_tokens
        # First message should be the summary
        assert result.compressed_messages[0]["role"] == "system"
        assert "对话历史摘要" in result.compressed_messages[0]["content"]

    def test_compress_preserves_recent_messages(self):
        """Recent messages should be preserved exactly."""
        client = self._make_client("摘要内容")
        msgs = []
        for i in range(20):
            msgs.append({"role": "user", "content": f"消息 {i}"})
            msgs.append({"role": "assistant", "content": f"回复 {i}"})

        result = compress_history(
            msgs, client=client, model="gpt-4o",
            max_messages=6, threshold_tokens=10,
        )
        # Last 6 messages should be preserved
        recent = result.compressed_messages[-6:]
        for i, msg in enumerate(recent):
            expected_idx = 40 - 6 + i  # 20 pairs = 40 messages, last 6
            assert msgs[expected_idx]["content"] == msg["content"]

    def test_compress_fallback_on_llm_failure(self):
        """When LLM fails, should fall back to truncation."""
        client = MagicMock()
        client.chat.completions.create.side_effect = Exception("API error")

        msgs = []
        for i in range(30):
            msgs.append({"role": "user", "content": f"消息 {i} " * 10})
            msgs.append({"role": "assistant", "content": f"回复 {i} " * 10})

        result = compress_history(
            msgs, client=client, model="gpt-4o",
            max_messages=10, threshold_tokens=10,
        )
        # Should still compress (with fallback)
        assert result.did_compress is True
        assert "截断" in result.summary

    def test_too_few_messages_no_compress(self):
        """If message count <= max_messages, no compression even if over threshold."""
        client = self._make_client()
        msgs = [
            {"role": "user", "content": "A" * 5000},
            {"role": "assistant", "content": "B" * 5000},
        ]
        result = compress_history(
            msgs, client=client, model="gpt-4o",
            max_messages=20, threshold_tokens=10,
        )
        # Only 2 messages, max_messages=20, so no compress
        assert result.did_compress is False


# ── CompressResult ─────────────────────────────────────────

class TestCompressResult:
    def test_saved_tokens(self):
        r = CompressResult(original_tokens=1000, compressed_tokens=300)
        assert r.saved_tokens == 700

    def test_compression_ratio(self):
        r = CompressResult(original_tokens=1000, compressed_tokens=300)
        assert r.compression_ratio == 0.3

    def test_zero_original(self):
        r = CompressResult(original_tokens=0, compressed_tokens=0)
        assert r.compression_ratio == 0.0
        assert r.saved_tokens == 0
