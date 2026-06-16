"""Daemon 模式 — llcode start/stop/status 的后台进程管理。

llcode start:
  1. 检查是否已有守护进程运行 (PID 文件)
  2. fork 一个后台进程, 启动 UI + 飞书桥
  3. 写 PID 文件, 日志重定向到 data/llcode.log
  4. 主进程退出, 守护进程持续运行

llcode stop:
  1. 读取 PID 文件
  2. 发送 SIGTERM (Windows: taskkill)
  3. 清理 PID 文件

llcode status:
  1. 读取 PID 文件, 检查进程是否存活
  2. 显示 LLM 提供商、飞书状态、记忆状态
"""
from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from .config import PROJECT_ROOT

logger = logging.getLogger(__name__)

PID_FILE = PROJECT_ROOT / "data" / "llcode.pid"
LOG_FILE = PROJECT_ROOT / "data" / "llcode.log"


def _ensure_data_dir() -> None:
    """确保 data 目录存在。"""
    (PROJECT_ROOT / "data").mkdir(parents=True, exist_ok=True)


def is_running() -> bool:
    """检查守护进程是否正在运行。"""
    pid = read_pid()
    if pid is None:
        return False
    return _is_pid_alive(pid)


def read_pid() -> int | None:
    """从 PID 文件读取进程 ID。"""
    if not PID_FILE.exists():
        return None
    try:
        text = PID_FILE.read_text().strip()
        if not text:
            return None
        return int(text)
    except (ValueError, OSError):
        return None


def write_pid(pid: int) -> None:
    """写入 PID 文件。"""
    PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(str(pid))


def remove_pid() -> None:
    """删除 PID 文件。"""
    try:
        PID_FILE.unlink()
    except FileNotFoundError:
        pass


def _is_pid_alive(pid: int) -> bool:
    """检查指定 PID 的进程是否存活。"""
    try:
        if sys.platform == "win32":
            # Windows: tasklist 检查
            result = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True, text=True, timeout=5,
            )
            return str(pid) in result.stdout
        else:
            # Unix: kill -0 检查
            os.kill(pid, 0)
            return True
    except (ProcessLookupError, PermissionError, subprocess.TimeoutExpired):
        return False


def start_daemon(config_path: str | None = None) -> int:
    """启动守护进程。

    Returns:
        0 = 成功启动, 1 = 已在运行, 2 = 启动失败
    """
    _ensure_data_dir()

    if is_running():
        pid = read_pid()
        print(f"LLCode 守护进程已在运行 (PID: {pid})")
        print(f"  日志: {LOG_FILE}")
        return 1

    # 构建启动命令
    cmd = [sys.executable, "-m", "llcode.daemon_server"]
    if config_path:
        cmd.extend(["--config", config_path])

    # 启动后台进程
    try:
        log_fh = open(LOG_FILE, "a", encoding="utf-8")
        if sys.platform == "win32":
            # Windows: 使用 CREATE_NEW_PROCESS_GROUP + DETACHED_PROCESS
            import subprocess
            CREATE_NEW_PROCESS_GROUP = 0x00000200
            DETACHED_PROCESS = 0x00000008
            proc = subprocess.Popen(
                cmd,
                stdout=log_fh,
                stderr=log_fh,
                stdin=subprocess.DEVNULL,
                creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
                cwd=str(PROJECT_ROOT),
            )
        else:
            # Unix: 简单的后台进程
            proc = subprocess.Popen(
                cmd,
                stdout=log_fh,
                stderr=log_fh,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
                cwd=str(PROJECT_ROOT),
            )

        # 等一小会确认进程启动
        time.sleep(1)
        if proc.poll() is not None:
            print(f"守护进程启动失败 (退出码: {proc.returncode})")
            print(f"查看日志: {LOG_FILE}")
            return 2

        write_pid(proc.pid)
        print(f"LLCode 守护进程已启动 (PID: {proc.pid})")
        print(f"  日志: {LOG_FILE}")
        return 0

    except Exception as e:
        print(f"启动失败: {e}")
        return 2


def stop_daemon() -> int:
    """停止守护进程。

    Returns:
        0 = 成功停止, 1 = 未在运行, 2 = 停止失败
    """
    pid = read_pid()
    if pid is None:
        print("LLCode 守护进程未运行")
        return 1

    if not _is_pid_alive(pid):
        print(f"进程 {pid} 已不存在, 清理 PID 文件")
        remove_pid()
        return 1

    try:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/F"],
                capture_output=True, timeout=10,
            )
        else:
            os.kill(pid, signal.SIGTERM)
            # 等待进程退出
            for _ in range(10):
                if not _is_pid_alive(pid):
                    break
                time.sleep(0.5)
            else:
                # 强制杀
                os.kill(pid, signal.SIGKILL)

        remove_pid()
        print(f"LLCode 守护进程已停止 (PID: {pid})")
        return 0

    except Exception as e:
        print(f"停止失败: {e}")
        return 2


def daemon_status() -> dict:
    """返回守护进程状态信息。"""
    pid = read_pid()
    running = is_running()
    return {
        "running": running,
        "pid": pid,
        "pid_file": str(PID_FILE),
        "log_file": str(LOG_FILE),
    }
