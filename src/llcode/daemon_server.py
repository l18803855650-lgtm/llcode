"""LLCode 守护进程服务器 — 由 llcode start 后台启动。

启动流程:
1. 解析 --config 参数
2. 加载配置、检测 Agent
3. 初始化记忆 (持久化 MainAgent)
4. 启动飞书桥
5. 启动本地 API 服务 (阻塞运行)
"""
from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
from pathlib import Path

from llcode.config import PROJECT_ROOT, load_config
from llcode.daemon import PID_FILE, write_pid
from llcode.agents import detect_all, save_detection

logger = logging.getLogger("llcode.daemon_server")


def setup_logging(log_file: Path | None = None) -> None:
    """配置日志。"""
    handlers = [logging.StreamHandler(sys.stdout)]
    if log_file:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=handlers,
    )


def main() -> int:
    parser = argparse.ArgumentParser(prog="llcode-daemon-server")
    parser.add_argument("--config", default=None, help="配置文件路径")
    args = parser.parse_args()

    setup_logging()
    logger.info("LLCode 守护进程启动中...")

    # 写入 PID (当前进程)
    write_pid(os.getpid())

    # 加载配置
    try:
        cfg = load_config(args.config)
    except Exception as e:
        logger.error(f"配置加载失败: {e}")
        return 1

    # 检测 Agent
    detected = detect_all()
    save_detection(detected, PROJECT_ROOT / "data" / "detection.json")
    logger.info(f"检测到 {sum(1 for i in detected.values() if i.found)} 个可用 Agent")

    # 显示活跃提供商
    provider = cfg.active_provider()
    if provider:
        logger.info(f"LLM 提供商: {provider.name} ({provider.model})")
    else:
        logger.warning("无 LLM 提供商, 将使用本地 codex 兜底")

    # 信号处理
    def _shutdown(signum, frame):
        logger.info(f"收到信号 {signum}, 正在关闭...")
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    # 启动 API 服务 (阻塞运行)。服务内部持有唯一的飞书桥实例,
    # 当 feishu.enabled=true 且凭证齐全时自动拉起长连接。
    try:
        logger.info(f"API: http://{cfg.ui.host}:{cfg.ui.port}")
        from llcode.ui import run_ui
        run_ui(cfg, PROJECT_ROOT, config_path=args.config)
    except KeyboardInterrupt:
        logger.info("收到 KeyboardInterrupt, 正在关闭...")
    except Exception as e:
        logger.error(f"守护进程异常退出: {e}")
        return 1
    finally:
        # 清理 PID 文件
        try:
            PID_FILE.unlink()
        except FileNotFoundError:
            pass
        logger.info("LLCode 守护进程已停止")

    return 0


if __name__ == "__main__":
    sys.exit(main())
