"""飞书扫码接入辅助。

提供:
- make_qr_data_url(text): 把任意文本/URL 生成为 PNG base64 data URL (前端直接 <img src>)。
- bot_applink(app_id): 生成"打开机器人"的飞书 applink, 用户用飞书 App 扫码即可打开并和机器人对话。
- authorize_qr_url(app_id, redirect_uri): 生成网页授权 URL (开发者自建应用的 OAuth)。

设计说明:
飞书开放平台没有"扫码即自动下发 app_id/app_secret"的公开 API, 自建应用的凭证需在
开放平台后台获取一次并填入 (UI 里有表单, 一次性)。填入后, "扫码接入"指的是:
生成机器人 applink 二维码 → 用户用飞书扫码打开机器人 → 在 UI 里一键启动长连接,
之后所有消息自动由 LLCode 主 Agent 接管回复。长连接模式无需公网 webhook。
"""
from __future__ import annotations

import base64
import io
from urllib.parse import quote


def make_qr_data_url(text: str) -> str:
    """把文本生成二维码 PNG, 返回 data URL。需要 qrcode 依赖。"""
    if not text:
        return ""
    try:
        import qrcode
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"qrcode 依赖未安装: {e}. 运行 pip install -e .[ui]") from e

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=8,
        border=2,
    )
    qr.add_data(text)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#2b2540", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def bot_applink(app_id: str) -> str:
    """生成"打开机器人"的飞书 applink。用飞书 App 扫码可直接打开机器人会话。"""
    app_id = (app_id or "").strip()
    if not app_id:
        return ""
    return f"https://applink.feishu.cn/client/bot/open?appId={quote(app_id)}"


def authorize_qr_url(app_id: str, redirect_uri: str, state: str = "llcode") -> str:
    """生成自建应用网页授权 URL (OAuth 2.0)。需开发者在后台配置 redirect_uri。"""
    app_id = (app_id or "").strip()
    if not app_id or not redirect_uri:
        return ""
    return (
        "https://open.feishu.cn/open-apis/authen/v1/authorize"
        f"?app_id={quote(app_id)}&redirect_uri={quote(redirect_uri, safe='')}"
        f"&response_type=code&state={quote(state)}"
    )
