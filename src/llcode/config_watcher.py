"""配置文件热加载 — 监控 config/local.yaml 变更后自动重载。

用法:
  watcher = ConfigWatcher(config_path, on_change=reload_runtime)
  watcher.start()  # 后台线程 polling
  watcher.stop()

原理 vs 依赖:
  - 不依赖 watchdog (外部库), 用上次修改时间 (mtime) polling
  - polling 间隔 5s, 不影响性能
  - 变更后去抖: 连续两次检测到变化超过 1s 才算
"""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from threading import Event, Thread
from typing import Callable

logger = logging.getLogger(__name__)

# 文件检测间隔 (秒)
_POLL_INTERVAL = 5.0

# 抖动容忍 (秒)
_DEBOUNCE = 1.0


class ConfigWatcher:
    """监控配置文件变更，变动后自动回调。"""

    def __init__(
        self,
        config_path: str | Path,
        on_change: Callable[[], None],
        *,
        poll_interval: float = _POLL_INTERVAL,
    ):
        self.config_path = Path(config_path)
        self.on_change = on_change
        self.poll_interval = poll_interval
        self._stop_event = Event()
        self._thread: Thread | None = None
        self._last_mtime: float = 0.0
        self._dirty_since: float = 0.0
        self._load_mtime()

    def _load_mtime(self) -> float:
        try:
            if self.config_path.exists():
                self._last_mtime = os.path.getmtime(self.config_path)
        except OSError:
            pass
        return self._last_mtime

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = Thread(target=self._run, daemon=True,
                              name="config-watcher")
        self._thread.start()
        logger.info(f"配置热加载启动: 监控 {self.config_path}")

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=3)

    def _run(self) -> None:
        while not self._stop_event.is_set():
            time.sleep(self.poll_interval)
            if self._stop_event.is_set():
                break
            try:
                current = os.path.getmtime(self.config_path)
            except OSError:
                continue
            if current == self._last_mtime:
                self._dirty_since = 0.0
                continue
            # 文件变了
            if self._dirty_since == 0.0:
                self._dirty_since = time.monotonic()
            elif time.monotonic() - self._dirty_since >= _DEBOUNCE:
                logger.info(f"配置已变更, 自动重载...")
                self._last_mtime = current
                self._dirty_since = 0.0
                try:
                    self.on_change()
                    logger.info("配置重载成功")
                except Exception as e:
                    logger.error(f"配置重载失败: {e}")