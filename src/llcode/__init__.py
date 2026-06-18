"""LLCode — 个人主 Agent 调度系统。

主 Agent 通过飞书/桌面与你对话, 把需求合理分工给本机已装的
codex/claude/zcode/antigravity, 并用五层记忆系统长期沉淀项目记忆。
"""

from .version import __tagline__, __title__, __version__


def ensure_utf8_io() -> None:
    """把进程的 stdout/stderr 强制为 UTF-8 (errors=replace)。

    Windows 默认是 GBK(cp936), rich/print 输出 emoji 等字符会触发
    UnicodeEncodeError('gbk' codec...) 导致整轮对话异常中断。这里统一兜底。
    """
    import sys
    for stream in (sys.stdout, sys.stderr):
        try:
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure:
                reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass


# 导入即生效, 保证任何入口 (cli / ui / daemon / 测试) 都不再因编码崩溃
ensure_utf8_io()
