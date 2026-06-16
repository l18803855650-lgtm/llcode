"""上下文压缩 — 当对话历史过长时自动压缩。

策略:
1. 当 history 的 token 数超过 context_compress_threshold 时触发压缩
2. 保留最近 N 条消息 (context_max_messages) 不压缩
3. 较早的消息用 LLM 生成一段摘要替代
4. 摘要作为 system 消息的一部分注入, 保持上下文连贯

参考: OpenClaw 的上下文压缩机制, 以及 Claude 的 conversation compaction。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from openai import OpenAI

logger = logging.getLogger(__name__)

# 非标准模型名 → 映射到 tiktoken 可识别的编码
_MODEL_ENCODING_MAP: dict[str, str] = {
    "deepseek-chat": "cl100k_base",
    "deepseek-coder": "cl100k_base",
    "deepseek-reasoner": "cl100k_base",
    "glm-4-flash": "cl100k_base",
    "glm-4-plus": "cl100k_base",
    "glm-4": "cl100k_base",
    "glm-4-long": "cl100k_base",
    "qwen-turbo": "cl100k_base",
    "qwen-plus": "cl100k_base",
    "qwen-max": "cl100k_base",
}


def _get_encoding(model: str):
    """获取 tiktoken 编码, 对非标准模型名做映射。"""
    import tiktoken
    try:
        return tiktoken.encoding_for_model(model)
    except KeyError:
        # 尝试映射
        for key, enc_name in _MODEL_ENCODING_MAP.items():
            if key in model.lower() or model.lower() in key:
                return tiktoken.get_encoding(enc_name)
        # 兜底: cl100k_base (GPT-4/4o 系列, 大多数新模型兼容)
        return tiktoken.get_encoding("cl100k_base")


def count_tokens(messages: list[dict[str, Any]], model: str = "gpt-4o") -> int:
    """估算消息列表的 token 数。

    使用 tiktoken 精确计数, 对非标准模型用 cl100k_base 近似。
    额外加上每条消息的格式化开销 (~4 tokens per message)。
    """
    if not messages:
        return 0
    enc = _get_encoding(model)
    total = 0
    for msg in messages:
        # 每条消息的格式化开销
        total += 4  # <im_start>{role}\n{content}<im_end>
        content = msg.get("content", "")
        if isinstance(content, str):
            total += len(enc.encode(content))
        elif isinstance(content, list):
            # 多模态消息 (text + image 等)
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    total += len(enc.encode(part.get("text", "")))
                elif isinstance(part, dict) and part.get("type") == "image_url":
                    total += 85  # 低分辨率图片的固定 token 数
        # tool_calls 的 token
        tool_calls = msg.get("tool_calls")
        if tool_calls:
            for tc in tool_calls:
                fn = tc.get("function", {})
                total += len(enc.encode(fn.get("name", "")))
                total += len(enc.encode(fn.get("arguments", "")))
    return total


@dataclass
class CompressResult:
    """压缩结果。"""
    original_messages: list[dict[str, Any]] = field(default_factory=list)
    compressed_messages: list[dict[str, Any]] = field(default_factory=list)
    summary: str = ""
    original_tokens: int = 0
    compressed_tokens: int = 0
    did_compress: bool = False

    @property
    def saved_tokens(self) -> int:
        return max(0, self.original_tokens - self.compressed_tokens)

    @property
    def compression_ratio(self) -> float:
        if self.original_tokens == 0:
            return 0.0
        return self.compressed_tokens / self.original_tokens


COMPRESS_SYSTEM_PROMPT = """你是一个对话摘要器。请将以下对话历史压缩成一段简洁的摘要, 保留:
1. 用户的关键需求和意图
2. 已做出的重要决策和结论
3. 已派出的子任务及其结果摘要
4. 用户表达的偏好和约束
5. 当前项目状态和进展

不要保留:
- 闲聊内容
- 重复的确认
- 具体的代码片段 (除非是关键决策)
- 工具调用的技术细节

输出格式: 一段连贯的中文摘要, 300-800 字。"""


def compress_history(
    messages: list[dict[str, Any]],
    *,
    client: OpenAI,
    model: str,
    max_messages: int = 20,
    threshold_tokens: int = 16000,
) -> CompressResult:
    """压缩对话历史。

    Args:
        messages: 完整的对话历史 (不含 system prompt)
        client: OpenAI 客户端
        model: 使用的模型
        max_messages: 保留最近 N 条消息不压缩
        threshold_tokens: 超过此 token 数才触发压缩

    Returns:
        CompressResult, 包含压缩后的消息列表和统计信息
    """
    result = CompressResult(original_messages=messages)
    result.original_tokens = count_tokens(messages, model)

    # 不需要压缩
    if result.original_tokens < threshold_tokens:
        result.compressed_messages = messages
        result.compressed_tokens = result.original_tokens
        return result

    # 消息太少, 不压缩
    if len(messages) <= max_messages:
        result.compressed_messages = messages
        result.compressed_tokens = result.original_tokens
        return result

    # 分割: 早期消息 (要压缩) + 最近消息 (保留)
    split_idx = len(messages) - max_messages
    early_messages = messages[:split_idx]
    recent_messages = messages[split_idx:]

    if not early_messages:
        result.compressed_messages = messages
        result.compressed_tokens = result.original_tokens
        return result

    # 生成摘要
    summary = _generate_summary(early_messages, client=client, model=model)
    result.summary = summary

    # 构建压缩后的消息列表
    summary_msg = {
        "role": "system",
        "content": f"[对话历史摘要]\n{summary}",
    }
    result.compressed_messages = [summary_msg] + recent_messages
    result.compressed_tokens = count_tokens(result.compressed_messages, model)
    result.did_compress = True

    logger.info(
        f"上下文压缩: {result.original_tokens} → {result.compressed_tokens} tokens "
        f"(节省 {result.saved_tokens}, 比率 {result.compression_ratio:.2f})"
    )

    return result


def _generate_summary(
    messages: list[dict[str, Any]],
    *,
    client: OpenAI,
    model: str,
) -> str:
    """用 LLM 生成对话摘要。"""
    # 把早期消息格式化为文本
    conversation_text = _format_messages_for_summary(messages)

    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": COMPRESS_SYSTEM_PROMPT},
                {"role": "user", "content": f"请压缩以下对话:\n\n{conversation_text}"},
            ],
            max_tokens=1000,
            temperature=0,
        )
        return resp.choices[0].message.content or ""
    except Exception as e:
        logger.warning(f"LLM 摘要生成失败, 使用截断兜底: {e}")
        # 兜底: 取每条消息的前 100 字符
        return _truncate_fallback(messages)


def _format_messages_for_summary(messages: list[dict[str, Any]]) -> str:
    """把消息列表格式化为文本, 供 LLM 摘要。"""
    lines: list[str] = []
    for msg in messages:
        role = msg.get("role", "unknown")
        content = msg.get("content", "")
        if isinstance(content, list):
            # 多模态: 只取文本部分
            text_parts = [
                p.get("text", "") for p in content
                if isinstance(p, dict) and p.get("type") == "text"
            ]
            content = " ".join(text_parts)

        # 截断过长的单条消息
        if len(content) > 500:
            content = content[:500] + "...(已截断)"

        # 工具调用摘要
        tool_calls = msg.get("tool_calls")
        if tool_calls:
            tc_summary = []
            for tc in tool_calls:
                fn = tc.get("function", {})
                tc_summary.append(f"[调用 {fn.get('name', '?')}]")
            content = " ".join(tc_summary) + " " + content

        if content:
            lines.append(f"[{role}] {content}")

    text = "\n".join(lines)
    # 总长度限制
    if len(text) > 8000:
        text = text[:8000] + "\n...(更早的对话已截断)"
    return text


def _truncate_fallback(messages: list[dict[str, Any]]) -> str:
    """LLM 不可用时的兜底: 简单截断拼接。"""
    lines: list[str] = []
    for msg in messages:
        role = msg.get("role", "unknown")
        content = msg.get("content", "")
        if isinstance(content, list):
            text_parts = [
                p.get("text", "") for p in content
                if isinstance(p, dict) and p.get("type") == "text"
            ]
            content = " ".join(text_parts)
        if content:
            lines.append(f"[{role}] {content[:100]}")
    return "对话摘要 (截断):\n" + "\n".join(lines[-20:])
