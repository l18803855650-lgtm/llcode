"""Daemon 健康看门狗 — 监控子进程、自动重启、优雅关闭。

用法:
  watchdog = DaemonWatchdog(child_pid=proc.pid, name="llcode-server",
                             max_restarts=3, health_check_port=9876)
  watchdog.start()  # 在后台线程运行
  watchdog.stop()
"""
from __future__ import annotations

import logging
import os
import time
from threading import Event, Thread
from typing import Callable

logger = logging.getLogger(__name__)

# 健康检查间隔 (秒)
_HEARTBEAT_INTERVAL = 10.0

# 连续无响应多少次视为死
_MAX_MISSED_HEARTBEATS = 3

# 重启间隔 (秒)
_RESTART_DELAY = 2.0


class DaemonWatchdog:
    """监控子进程健康，异常时自动重启。

    策略:
      - 每 10s 发一次心跳 (通过 pid 存活检测)
      - 连续 3 次无响应 → 认为已死 → kill → 重启
      - 最多连续重启 max_restarts 次
      - 超出上限则放弃
    """

    def __init__(
        self,
        child_pid: int,
        *,
        name: str = "llcode",
        max_restarts: int = 3,
        on_restart: Callable[[], int | None] | None = None,
    ):
        self.child_pid = child_pid
        self.name = name
        self.max_restarts = max_restarts
        self.on_restart = on_restart  # 返回新 pid 或 None
        self._stop_event = Event()
        self._thread: Thread | None = None
        self._restart_count = 0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = Thread(target=self._run, daemon=True, name=f"{self.name}-watchdog")
        self._thread.start()
        logger.info(f"看门狗启动: 监控 PID {self.child_pid}")

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=5)
        logger.info("看门狗停止")

    def _run(self) -> None:
        missed = 0
        while not self._stop_event.is_set():
            time.sleep(_HEARTBEAT_INTERVAL)
            if self._stop_event.is_set():
                break
            alive = self._check_alive()
            if alive:
                missed = 0
                continue
            missed += 1
            logger.warning(f"看门狗: 心跳丢失 ({missed}/{_MAX_MISSED_HEARTBEATS})")
            if missed >= _MAX_MISSED_HEARTBEATS:
                self._handle_death()
                return

    def _check_alive(self) -> bool:
        """检查子进程是否存活。"""
        try:
            pid = self.child_pid
            if os.name == "nt":
                # Windows: tasklist /FI "PID eq {pid}"
                import subprocess
                r = subprocess.run(
                    ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                    capture_output=True, text=True, timeout=5,
                )
                return str(pid) in r.stdout
            else:
                # Unix: kill(pid, 0)
                os.kill(pid, 0)
                return True
        except (OSError, subprocess.TimeoutExpired, Exception):
            return False

    def _handle_death(self) -> None:
        """处理子进程死亡。"""
        self._restart_count += 1
        if self._restart_count > self.max_restarts:
            logger.error(f"看门狗: 已达最大重启次数 ({self.max_restarts}), 放弃")
            return

        logger.warning(f"看门狗: 子进程死亡, 重启 ({self._restart_count}/{self.max_restarts})...")
        time.sleep(_RESTART_DELAY)

        # 先确保旧进程真没了
        if self._check_alive():
            try:
                if os.name == "nt":
                    os.system(f"taskkill /F /PID {self.child_pid} 2>nul")
                else:
                    os.kill(self.child_pid, 9)
            except Exception:
                pass
            time.sleep(1)

        # 调用重启回调
        if self.on_restart:
            try:
                new_pid = self.on_restart()
                if new_pid:
                    self.child_pid = new_pid
                    self._restart_count -= 1  # 成功重启一次抵一次
                    logger.info(f"看门狗: 成功重启, 新 PID {new_pid}")
            except Exception as e:
                logger.error(f"看门狗: 重启失败: {e}")