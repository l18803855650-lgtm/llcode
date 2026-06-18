"""Agent 检测结果缓存 — 避免高频 shell 探测。

detect_all() 每调一次就对 5 个 agent 各跑一次 --version subprocess。
UI / 飞书 status 可能每秒轮询, 缓存可减少大量不必要的进程创建。

用法:
    from .detection_cache import get_cached_detection
    detected = get_cached_detection(ttl=30.0)
"""
from __future__ import annotations

import time
from typing import Any

from .detector import AgentInfo, detect_all

_cache: dict[str, Any] | None = None
_cache_time: float = 0.0
_lock: Any = None  # 延迟导入 threading.Lock 避免 import 时创建


def _get_lock():
    global _lock
    if _lock is None:
        import threading
        _lock = threading.Lock()
    return _lock


def get_cached_detection(ttl: float = 30.0) -> dict[str, AgentInfo]:
    """返回缓存的检测结果。超过 ttl 秒自动刷新。

    Args:
        ttl: 缓存有效期（秒）。传入 0 则强制刷新。

    Returns:
        {agent_name: AgentInfo}
    """
    global _cache, _cache_time
    now = time.monotonic()
    if _cache is not None and ttl > 0 and (now - _cache_time) < ttl:
        return _cache
    with _get_lock():
        # 双重检查
        if _cache is not None and ttl > 0 and (now - _cache_time) < ttl:
            return _cache
        _cache = detect_all()
        _cache_time = time.monotonic()
    return _cache


def invalidate_cache() -> None:
    """强制下次调用 refresh。"""
    global _cache, _cache_time
    with _get_lock():
        _cache = None
        _cache_time = 0.0