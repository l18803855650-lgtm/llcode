"""Minimal local web console for LLCode + Feishu."""
from __future__ import annotations

import asyncio
import io
import json
import threading
import webbrowser
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from flask import Flask, Response, redirect, render_template_string, request, url_for
import yaml

from ..config import Config, load_config
from ..feishu import FeishuBridge, load_feishu_state, save_feishu_state
from ..memory import MemoryStore


def _now_iso() -> str:
    import datetime as dt

    return dt.datetime.now().isoformat(timespec="seconds")


def _mask(value: str) -> str:
    if not value:
        return "未配置"
    if len(value) <= 10:
        return "已配置"
    return f"{value[:6]}...{value[-4:]}"


def build_qr_svg(url: str) -> str:
    """Return inline SVG for a URL, or an empty string if qrcode is unavailable."""
    if not url:
        return ""
    try:
        import qrcode
        from qrcode.image.svg import SvgPathImage

        image = qrcode.make(url, image_factory=SvgPathImage, box_size=8)
        buf = io.BytesIO()
        image.save(buf)
        return buf.getvalue().decode("utf-8")
    except Exception:
        return ""


def registration_label(status: str) -> str:
    return {
        "starting": "生成中",
        "waiting_for_scan": "等待扫码",
        "polling": "等待授权",
        "paired": "已接入",
        "cancelled": "已取消",
        "failed": "失败",
    }.get(status or "", status or "-")


HTML = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  {% if registration_running and not status.configured %}
  <meta http-equiv="refresh" content="2">
  {% endif %}
  <title>LLCode 控制台</title>
  <style>
    :root{color-scheme:light;--bg:#f5f7fb;--panel:#fff;--line:#d9e0ea;--text:#172033;--muted:#667085;--accent:#2563eb;--good:#117a44;--warn:#9a6700;--bad:#b42318;}
    body{margin:0;font:14px/1.5 ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif;background:var(--bg);color:var(--text);}
    .wrap{max-width:1180px;margin:0 auto;padding:24px;}
    .top{display:flex;justify-content:space-between;gap:16px;align-items:flex-start;margin-bottom:16px;}
    h1{margin:0;font-size:28px;line-height:1.2;}
    h2{margin:0 0 12px;font-size:17px;line-height:1.3;}
    .grid{display:grid;grid-template-columns:1.05fr .95fr;gap:16px;align-items:start;}
    .card{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:16px;box-shadow:0 1px 2px rgba(16,24,40,.04);}
    .row{display:grid;grid-template-columns:138px 1fr;gap:8px 12px;align-items:start;}
    .label{color:var(--muted);}
    .value{word-break:break-word;}
    .muted{color:var(--muted);}
    .status{display:inline-block;padding:2px 8px;border-radius:999px;background:#eef4ff;color:#1d4ed8;font-weight:600;font-size:12px;}
    .ok{background:#e8f6ee;color:var(--good);}
    .bad{background:#fbeae8;color:var(--bad);}
    .warn{background:#fff7df;color:var(--warn);}
    .actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
    .btn{display:inline-block;padding:8px 12px;border:1px solid var(--line);border-radius:6px;background:#fff;color:var(--text);text-decoration:none;cursor:pointer}
    .btn.primary{background:var(--accent);border-color:var(--accent);color:#fff}
    .btn.good{background:#117a44;border-color:#117a44;color:#fff}
    .btn.bad{background:#b42318;border-color:#b42318;color:#fff}
    .btn[disabled]{opacity:.5;cursor:not-allowed}
    input,textarea,select{width:100%;box-sizing:border-box;border:1px solid var(--line);border-radius:6px;padding:8px 10px;font:inherit;background:#fff;color:var(--text);}
    textarea{min-height:96px;resize:vertical}
    form{display:grid;gap:10px}
    details{border-top:1px solid var(--line);margin-top:14px;padding-top:12px}
    summary{cursor:pointer;font-weight:650}
    .qr{margin-top:12px;display:flex;align-items:center;justify-content:center;min-height:240px;border:1px solid var(--line);border-radius:8px;background:#fff}
    .qr svg{width:min(260px,80vw);height:auto}
    .notice{border:1px solid var(--line);border-radius:8px;padding:10px 12px;background:#fafbfc;color:var(--muted)}
    .events{max-height:400px;overflow:auto;display:grid;gap:8px}
    .event{border:1px solid var(--line);border-radius:6px;padding:10px;background:#fafbfc}
    .event .meta{color:var(--muted);font-size:12px;margin-bottom:4px}
    .footer{margin-top:12px;color:var(--muted);font-size:12px}
    code,pre{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;}
    pre{white-space:pre-wrap;word-break:break-word;margin:0}
    @media (max-width: 920px){.grid{grid-template-columns:1fr}.row{grid-template-columns:1fr}.top{display:block}}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="top">
      <div>
        <h1>LLCode 控制台</h1>
        <div class="muted">本地 Agent 调度器 + 飞书扫码入口</div>
      </div>
      <div class="actions">
        <a class="btn" href="{{ url_for('refresh') }}">刷新</a>
      </div>
    </div>

    <div class="grid">
      <section class="card">
        <h2>飞书一键接入</h2>
        <div class="row">
          <div class="label">接入方式</div>
          <div class="value">
            {% if status.configured %}
              <span class="status ok">已扫码/已配置</span>
            {% elif registration_running %}
              <span class="status warn">等待扫码</span>
            {% else %}
              <span class="status">扫码优先</span>
            {% endif %}
          </div>
          <div class="label">App ID</div>
          <div class="value">{{ masked_app_id }}</div>
          <div class="label">长连接</div>
          <div class="value">
            <span class="status {{ 'ok' if status.connected else 'bad' if status.last_error else '' }}">
              {{ '已连接' if status.connected else '未连接' }}
            </span>
            <span class="muted">{{ '运行中' if status.running else '未运行' }}</span>
          </div>
          <div class="label">主回复</div>
          <div class="value">
            <span class="status {{ 'ok' if status.reply_ready else 'warn' }}"> 
              {{ status.reply_backend if status.reply_ready else '未就绪' }}
            </span>
            <span class="muted">{{ status.reply_detail }}</span>
          </div>
          <div class="label">扫码状态</div>
          <div class="value">{{ registration_label(feishu_state.registration_status) }}</div>
          <div class="label">最后事件</div>
          <div class="value">{{ status.last_event_at or '-' }}</div>
          <div class="label">最后错误</div>
          <div class="value">{{ status.last_error or '-' }}</div>
        </div>

        {% if not status.configured %}
          <p class="notice">
            默认不需要手填 App Secret。点击下面按钮后，用飞书扫码创建并授权一个 LLCode 个人应用；扫码成功后，LLCode 会把返回的凭证写入本机 <code>config/local.yaml</code>。
          </p>
        {% endif %}
        {% if not status.reply_ready %}
          <p class="notice">
            主 Agent 还没有可用回复后端。可以在 <code>config/local.yaml</code> 填 <code>llm.api_key</code>，也可以安装并登录本机 <code>codex</code>，让 LLCode 自动使用 <code>codex exec</code> 作为本地回复后端。
          </p>
        {% endif %}
        {% if stale_registration %}
          <p class="notice">
            上一次二维码已经没有后台轮询任务监听了，请重新生成一个新的扫码二维码。
          </p>
        {% endif %}

        <div class="actions">
          {% if not status.configured %}
            <a class="btn primary" href="{{ url_for('start_pairing') }}">生成扫码接入二维码</a>
          {% else %}
            <a class="btn good" href="{{ url_for('start_bridge') }}">启动飞书连接</a>
            <a class="btn bad" href="{{ url_for('stop_bridge') }}">停止连接</a>
            <a class="btn" href="{{ url_for('device_auth') }}">生成用户授权二维码</a>
          {% endif %}
          {% if registration_running %}
            <a class="btn bad" href="{{ url_for('cancel_pairing') }}">取消扫码</a>
          {% endif %}
        </div>

        {% if feishu_state.registration_qr_svg and not stale_registration %}
          <div class="qr">{{ feishu_state.registration_qr_svg|safe }}</div>
          <div class="footer">请用飞书扫码。二维码有效期约 {{ feishu_state.registration_expires_in or 600 }} 秒。</div>
        {% elif feishu_state.registration_url and not stale_registration %}
          <div class="footer">二维码库不可用时，可打开授权链接：<a href="{{ feishu_state.registration_url }}" target="_blank">{{ feishu_state.registration_url }}</a></div>
        {% endif %}

        {% if feishu_state.verification_qr_svg %}
          <div class="qr">{{ feishu_state.verification_qr_svg|safe }}</div>
          <div class="footer">用户授权码 <code>{{ feishu_state.user_code }}</code>，{{ feishu_state.expires_in }} 秒内有效。</div>
        {% elif feishu_state.verification_uri_complete %}
          <div class="footer">用户授权链接：<a href="{{ feishu_state.verification_uri_complete }}" target="_blank">{{ feishu_state.verification_uri_complete }}</a></div>
        {% endif %}

        <details>
          <summary>开发者设置/手填兜底</summary>
          <p class="muted">只有企业禁用了官方扫码创建应用，或你要接入已有自建应用时，才需要在这里手动填写。</p>
          <form method="post" action="{{ url_for('save_config') }}">
            <div>
              <div class="label">App ID</div>
              <input name="app_id" value="{{ feishu.app_id }}">
            </div>
            <div>
              <div class="label">App Secret</div>
              <input name="app_secret" type="password" value="{{ feishu.app_secret }}">
            </div>
            <div>
              <div class="label">Encrypt Key</div>
              <input name="encrypt_key" value="{{ feishu.encrypt_key }}">
            </div>
            <div>
              <div class="label">Verification Token</div>
              <input name="verification_token" value="{{ feishu.verification_token }}">
            </div>
            <div>
              <div class="label">Domain</div>
              <input name="domain" value="{{ feishu.domain }}">
            </div>
            <div>
              <div class="label">Project</div>
              <input name="project" value="{{ feishu.project }}">
            </div>
            <div>
              <div class="label">Mode</div>
              <select name="mode">
                {% for item in ['chat','plan','build'] %}
                <option value="{{ item }}" {% if feishu.mode == item %}selected{% endif %}>{{ item }}</option>
                {% endfor %}
              </select>
            </div>
            <div>
              <div class="label">Scopes (one per line)</div>
              <textarea name="scopes">{{ '\\n'.join(feishu.scopes) }}</textarea>
            </div>
            <label><input type="checkbox" name="enabled" {% if feishu.enabled %}checked{% endif %}> 启用飞书桥</label>
            <label><input type="checkbox" name="auto_reply" {% if feishu.auto_reply %}checked{% endif %}> 自动回复</label>
            <div class="actions">
              <button class="btn primary" type="submit">保存配置</button>
            </div>
          </form>
        </details>
      </section>

      <section class="card">
        <h2>本地消息测试</h2>
        <form method="post" action="{{ url_for('send_test') }}">
          <div>
            <div class="label">模拟发送给主 Agent</div>
            <textarea name="message" placeholder="输入要交给 LLCode 主 Agent 的消息"></textarea>
          </div>
          <div class="actions">
            <button class="btn primary" type="submit">发送到主 Agent</button>
          </div>
        </form>
        <div class="footer">这只验证本地链路；飞书里真正收发消息需要先完成扫码接入并启动长连接。</div>
      </section>

      <section class="card">
        <h2>最近事件</h2>
        <div class="events">
          {% for e in feishu_state.events|reverse %}
            <div class="event">
              <div class="meta">{{ e.timestamp }} | {{ e.type }}</div>
              <pre>{{ e.message }}</pre>
            </div>
          {% else %}
            <div class="muted">暂无事件</div>
          {% endfor %}
        </div>
      </section>

      <section class="card">
        <h2>当前 API 状态</h2>
        <pre>{{ status_json }}</pre>
      </section>
    </div>
  </div>
</body>
</html>"""


class UiRuntime:
    def __init__(self, config: Config, project_root: Path, *, config_path: str | None = None):
        self.config = config
        self.project_root = project_root
        self.config_path = config_path
        self.state_path = project_root / "data" / "feishu_state.json"
        self._registration_thread: threading.Thread | None = None
        self._registration_cancel = threading.Event()
        self._registration_lock = threading.Lock()
        self._build_bridge()

    def _build_bridge(self) -> None:
        self.bridge = FeishuBridge(
            self.config,
            state_path=self.state_path,
            memory_factory=lambda project: MemoryStore(self.config.memory_root_path),
            detection_path=self.project_root / "data" / "detection.json",
        )

    def reload_config(self) -> None:
        self.config = load_config(self.config_path)
        self._build_bridge()

    @property
    def feishu_state(self):
        return load_feishu_state(self.state_path)

    @property
    def registration_running(self) -> bool:
        return bool(self._registration_thread and self._registration_thread.is_alive())

    def record_event(self, event_type: str, message: str, **extra: Any) -> None:
        st = load_feishu_state(self.state_path)
        st.last_event_at = _now_iso()
        st.last_message = message
        if event_type == "failed":
            st.last_error = message
        event = {"type": event_type, "timestamp": st.last_event_at, "message": message}
        event.update(extra)
        st.events.append(event)
        save_feishu_state(self.state_path, st)

    def save_config(self) -> None:
        path = Path(self.config_path) if self.config_path else self.project_root / "config" / "local.yaml"
        data: dict[str, Any] = {}
        if path.exists():
            loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            if isinstance(loaded, dict):
                data = loaded
        elif (self.project_root / "config" / "config.example.yaml").exists():
            loaded = yaml.safe_load((self.project_root / "config" / "config.example.yaml").read_text(encoding="utf-8")) or {}
            if isinstance(loaded, dict):
                data = loaded
        data["feishu"] = {
            "app_id": self.config.feishu.app_id,
            "app_secret": self.config.feishu.app_secret,
            "encrypt_key": self.config.feishu.encrypt_key,
            "verification_token": self.config.feishu.verification_token,
            "domain": self.config.feishu.domain,
            "enabled": self.config.feishu.enabled,
            "auto_reply": self.config.feishu.auto_reply,
            "project": self.config.feishu.project,
            "mode": self.config.feishu.mode,
            "scopes": self.config.feishu.scopes,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")

    def start_app_registration(self) -> tuple[bool, str]:
        with self._registration_lock:
            if self.registration_running:
                return False, "扫码接入已经在等待中"
            st = load_feishu_state(self.state_path)
            st.registration_status = ""
            st.registration_url = ""
            st.registration_qr_svg = ""
            st.registration_expires_in = 0
            save_feishu_state(self.state_path, st)
            self._registration_cancel = threading.Event()
            self._registration_thread = threading.Thread(
                target=self.run_app_registration,
                name="llcode-feishu-pairing",
                daemon=True,
            )
            self._registration_thread.start()
        return True, "已生成飞书扫码接入任务"

    def cancel_app_registration(self) -> tuple[bool, str]:
        if not self.registration_running:
            return False, "当前没有等待中的扫码接入任务"
        self._registration_cancel.set()
        st = load_feishu_state(self.state_path)
        st.registration_status = "cancelled"
        save_feishu_state(self.state_path, st)
        self.record_event("skipped", "已取消飞书扫码接入")
        return True, "已取消扫码接入"

    def run_app_registration(self, register_app_func: Callable[..., dict[str, Any]] | None = None) -> tuple[bool, str]:
        self._set_registration_state("starting", "", 0, "")
        self.record_event("started", "正在生成飞书扫码接入二维码")
        try:
            if register_app_func is None:
                from lark_oapi import register_app as register_app_func

            def on_qr_code(info: dict[str, Any]) -> None:
                url = info.get("url", "")
                expire_in = int(info.get("expire_in", 0) or 0)
                self._set_registration_state("waiting_for_scan", url, expire_in, build_qr_svg(url))
                self.record_event("output", "飞书扫码接入二维码已生成")

            def on_status_change(info: dict[str, Any]) -> None:
                status = info.get("status", "")
                st = load_feishu_state(self.state_path)
                previous = st.registration_status
                st.registration_status = status or previous
                save_feishu_state(self.state_path, st)
                if status and status != previous:
                    self.record_event("output", f"飞书扫码状态: {status}")

            result = register_app_func(
                on_qr_code=on_qr_code,
                on_status_change=on_status_change,
                source="llcode",
                cancel_event=self._registration_cancel,
                app_preset={
                    "name": "{user} 的 LLCode",
                    "desc": "本机个人 Agent 调度器，用于把飞书消息转发给 LLCode。",
                },
            )
            client_id = result.get("client_id") if isinstance(result, dict) else ""
            client_secret = result.get("client_secret") if isinstance(result, dict) else ""
            if not client_id or not client_secret:
                raise RuntimeError("飞书没有返回 client_id/client_secret")

            self.config.feishu.app_id = client_id
            self.config.feishu.app_secret = client_secret
            self.config.feishu.enabled = True
            self.save_config()
            self.reload_config()

            st = load_feishu_state(self.state_path)
            st.registration_status = "paired"
            st.registration_user_info = result.get("user_info", {}) if isinstance(result.get("user_info", {}), dict) else {}
            st.paired_at = _now_iso()
            st.registration_url = ""
            st.registration_qr_svg = ""
            st.registration_expires_in = 0
            st.verification_uri = ""
            st.verification_uri_complete = ""
            st.verification_qr_svg = ""
            st.user_code = ""
            st.device_code = ""
            st.expires_in = 0
            st.last_error = ""
            save_feishu_state(self.state_path, st)
            self.record_event("completed", "飞书扫码接入完成，App ID / Secret 已写入 config/local.yaml")
            self.bridge.start()
            return True, "飞书扫码接入完成"
        except Exception as e:  # noqa: BLE001
            st = load_feishu_state(self.state_path)
            st.registration_status = "failed"
            save_feishu_state(self.state_path, st)
            self.record_event("failed", f"飞书扫码接入失败: {e}")
            return False, f"飞书扫码接入失败: {e}"

    def _set_registration_state(self, status: str, url: str, expire_in: int, qr_svg: str) -> None:
        st = load_feishu_state(self.state_path)
        st.registration_status = status
        st.registration_url = url
        st.registration_expires_in = expire_in
        st.registration_qr_svg = qr_svg
        st.last_event_at = _now_iso()
        save_feishu_state(self.state_path, st)


def create_app(runtime: UiRuntime) -> Flask:
    app = Flask(__name__)
    app.config["JSON_AS_ASCII"] = False

    @app.get("/")
    def index() -> str:
        status = runtime.bridge.status()
        feishu = runtime.config.feishu
        state = runtime.feishu_state
        stale_registration = (
            not status.configured
            and not runtime.registration_running
            and bool(state.registration_qr_svg or state.registration_url)
            and state.registration_status in ("starting", "waiting_for_scan", "polling")
        )
        return render_template_string(
            HTML,
            status=status,
            status_json=json.dumps(runtime.bridge.to_dict(), ensure_ascii=False, indent=2),
            feishu=feishu,
            feishu_state=state,
            registration_running=runtime.registration_running,
            stale_registration=stale_registration,
            registration_label=registration_label,
            masked_app_id=_mask(feishu.app_id),
            oauth_url=build_oauth_url(runtime.config),
        )

    @app.get("/refresh")
    def refresh():
        return redirect(url_for("index"))

    @app.get("/pairing/start")
    def start_pairing():
        ok, msg = runtime.start_app_registration()
        if not ok:
            runtime.record_event("skipped", msg)
        return redirect(url_for("index"))

    @app.get("/pairing/cancel")
    def cancel_pairing():
        ok, msg = runtime.cancel_app_registration()
        if not ok:
            runtime.record_event("skipped", msg)
        return redirect(url_for("index"))

    @app.post("/config/feishu")
    def save_config():
        form = request.form
        runtime.config.feishu.app_id = form.get("app_id", "")
        runtime.config.feishu.app_secret = form.get("app_secret", "")
        runtime.config.feishu.encrypt_key = form.get("encrypt_key", "")
        runtime.config.feishu.verification_token = form.get("verification_token", "")
        runtime.config.feishu.domain = form.get("domain", "https://open.feishu.cn")
        runtime.config.feishu.project = form.get("project", "llcode")
        runtime.config.feishu.mode = form.get("mode", "chat")
        runtime.config.feishu.enabled = "enabled" in form
        runtime.config.feishu.auto_reply = "auto_reply" in form
        runtime.config.feishu.scopes = [line.strip() for line in form.get("scopes", "").splitlines() if line.strip()]
        runtime.save_config()
        runtime.reload_config()
        runtime.record_event("completed", "飞书开发者配置已保存")
        if runtime.config.feishu.enabled and runtime.config.feishu.app_id and runtime.config.feishu.app_secret:
            runtime.bridge.start()
        return redirect(url_for("index"))

    @app.get("/auth/device")
    def device_auth():
        ok, msg = start_device_auth(runtime)
        runtime.record_event("completed" if ok else "failed", msg)
        return redirect(url_for("index"))

    @app.get("/oauth/callback")
    def oauth_callback():
        st = load_feishu_state(runtime.state_path)
        st.oauth_code = request.args.get("code", "")
        st.oauth_state = request.args.get("state", "")
        save_feishu_state(runtime.state_path, st)
        runtime.record_event(
            "completed" if st.oauth_code else "failed",
            "OAuth callback received" if st.oauth_code else "OAuth callback missing code",
        )
        return redirect(url_for("index"))

    @app.get("/bridge/start")
    def start_bridge():
        runtime.reload_config()
        runtime.bridge.start()
        return redirect(url_for("index"))

    @app.get("/bridge/stop")
    def stop_bridge():
        runtime.bridge.stop()
        return redirect(url_for("index"))

    @app.post("/send-test")
    def send_test():
        msg = request.form.get("message", "").strip()
        if msg:
            reply = runtime.bridge._handle_text(msg)  # noqa: SLF001
            runtime.record_event("output", f"{msg}\n\n{reply}")
        return redirect(url_for("index"))

    @app.get("/api/status")
    def api_status() -> Response:
        return app.response_class(
            response=json.dumps(runtime.bridge.to_dict(), ensure_ascii=False),
            mimetype="application/json",
        )

    @app.get("/api/state")
    def api_state() -> Response:
        return app.response_class(
            response=json.dumps(asdict(runtime.feishu_state), ensure_ascii=False),
            mimetype="application/json",
        )

    return app


def start_device_auth(runtime: UiRuntime) -> tuple[bool, str]:
    if not runtime.config.feishu.app_id:
        return False, "Feishu app_id is required; please complete scan pairing first"
    try:
        from lark_oapi.channel.auth.device_flow import DeviceFlowClient

        async def _start():
            client = DeviceFlowClient(
                runtime.config.feishu.app_id,
                runtime.config.feishu.app_secret,
                domain=runtime.config.feishu.domain,
            )
            try:
                return await client.start(runtime.config.feishu.scopes)
            finally:
                await client.close()

        init = asyncio.run(_start())
        st = load_feishu_state(runtime.state_path)
        st.verification_uri = init.verification_uri
        st.verification_uri_complete = init.verification_uri_complete
        st.verification_qr_svg = build_qr_svg(init.verification_uri_complete)
        st.user_code = init.user_code
        st.device_code = init.device_code
        st.expires_in = init.expires_in
        save_feishu_state(runtime.state_path, st)
        return True, f"Device authorization created: {init.verification_uri_complete}"
    except Exception as e:  # noqa: BLE001
        return False, f"Device authorization failed: {e}"


def build_oauth_url(config: Config) -> str:
    if not config.feishu.app_id:
        return ""
    state = "llcode"
    redirect_uri = f"http://{config.ui.host}:{config.ui.port}/oauth/callback"
    base = config.feishu.domain.rstrip("/")
    return (
        f"{base}/open-apis/authen/v1/index"
        f"?app_id={quote(config.feishu.app_id)}"
        f"&redirect_uri={quote(redirect_uri, safe='')}"
        f"&state={quote(state)}"
    )


def run_ui(config: Config, project_root: Path, *, config_path: str | None = None) -> None:
    runtime = UiRuntime(config, project_root, config_path=config_path)
    app = create_app(runtime)
    if config.ui.open_browser:
        def _open():
            webbrowser.open(f"http://{config.ui.host}:{config.ui.port}")
        threading.Timer(1.0, _open).start()
    app.run(host=config.ui.host, port=config.ui.port, debug=False, use_reloader=False)
