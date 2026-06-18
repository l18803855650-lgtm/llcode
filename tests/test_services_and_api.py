from __future__ import annotations

from llcode.agents.detector import AgentInfo
from llcode.agents.runner import AgentAdapter, AgentRunResult, run_adapter
from llcode.agents.transport import TransportResult
from llcode.config import Config, LLMProvider
from llcode.memory import MemoryStore
from llcode.orchestrator.builtin_tools import BuiltinToolContext, BuiltinToolExecutor
from llcode.orchestrator.approval import ApprovalPolicy
from llcode.orchestrator.main_agent import MainAgent, TurnResult
from llcode.services.api import api_error, api_success
from llcode.services.agent_registry import AgentRegistryService
from llcode.services.conversation import ConversationService
from llcode.services.execution import ExecutionEventSink, ExecutionService
from llcode.services.memory import MemoryService
from llcode.services.provider import ProviderService
from llcode.session import SessionStore
from llcode.ui.server import create_flask_app, execution, runtime


def test_api_success_and_error_keep_legacy_fields():
    ok = api_success({"status": "processing", "execution_id": "abc"})
    assert ok["ok"] is True
    assert ok["data"]["execution_id"] == "abc"
    assert ok["status"] == "processing"

    err = api_error("bad", "坏了")
    assert err["ok"] is False
    assert err["error"]["code"] == "bad"
    assert err["status"] == "error"
    assert err["message"] == "坏了"


def test_provider_service_returns_stable_dto():
    cfg = Config()
    cfg.providers["deepseek"] = LLMProvider(
        name="deepseek",
        base_url="https://api.deepseek.com/v1",
        api_key="sk-live-123456",
        model="deepseek-chat",
        max_tokens=64000,
    )
    cfg.orchestrator.main_provider = "deepseek"

    items = ProviderService(cfg).list()

    assert items[0]["name"] == "deepseek"
    assert items[0]["active"] is True
    assert items[0]["key_masked"].startswith("sk-l")
    assert "reasoning_levels" in items[0]


def test_agent_registry_can_save_without_detection(tmp_path):
    cfg = Config()
    cfg_path = tmp_path / "local.yaml"
    service = AgentRegistryService(cfg, refresh=False)

    ok, msg = service.save_custom(
        {"name": "helper", "command": "echo {prompt}", "timeout": 5},
        config_path=str(cfg_path),
    )

    assert ok is True
    assert msg == ""
    assert "helper" in cfg_path.read_text(encoding="utf-8")


def test_memory_service_snapshot_shape(tmp_path):
    memory = MemoryStore(tmp_path / "memory")
    memory.add_episodic(
        project="global",
        user_message="hello",
        agents=["self"],
        action="reply",
        result="ok",
    )

    snap = MemoryService(memory).snapshot()

    assert "core" in snap
    assert "events" in snap
    assert snap["events"][-1]["user_message"] == "hello"
    assert "procedures" in snap


def test_conversation_service_returns_frontend_stable_ids(tmp_path):
    store = SessionStore(tmp_path / "sessions.db")
    service = ConversationService(store)
    conv = service.create(project="demo")
    store.save_message(conv["conversation_id"], "user", "hello")

    messages = service.messages(conv["conversation_id"])

    assert conv["id"] == conv["conversation_id"]
    assert messages[0]["message_id"] == messages[0]["id"]
    assert messages[0]["conversation_id"] == conv["conversation_id"]


def test_execution_service_tracks_multiple_records():
    svc = ExecutionService(load_existing=False)
    a = svc.start("task a", "chat")
    b = svc.start("task b", "build")

    svc.log(a.execution_id, "first")
    svc.cancel(b.execution_id)

    assert svc.get(a.execution_id).logs[0]["text"] == "first"
    assert svc.get(b.execution_id).cancel_requested is True
    assert a.execution_id != b.execution_id


def test_execution_service_persists_records(tmp_path):
    svc = ExecutionService(tmp_path / "execs", load_existing=False)
    rec = svc.start("persist me", "chat")
    svc.complete(rec.execution_id, status="completed", reply="done")

    loaded = ExecutionService(tmp_path / "execs", load_existing=True)
    restored = loaded.get(rec.execution_id)

    assert restored is not None
    assert restored.status == "completed"
    assert restored.reply == "done"


def test_plan_runner_uses_explicit_execution_sink(tmp_path, monkeypatch):
    cfg = Config()
    cfg.memory.root = str(tmp_path / "memory")
    memory = MemoryStore(cfg.memory_root_path)
    detected = {
        "codex": AgentInfo(
            name="codex",
            found=True,
            path="codex",
            version="test",
            non_interactive_ok=True,
            status="ready",
        )
    }
    agent = MainAgent(cfg, memory, detected)

    def fake_run(agent_name, task, on_chunk=None):
        return AgentRunResult(agent=agent_name, success=True, summary="ok")

    monkeypatch.setattr(agent, "_run_configured_agent", fake_run)
    svc = ExecutionService(load_existing=False)
    rec = svc.start("build something", "chat")
    sink = ExecutionEventSink(svc, rec.execution_id)

    out = agent._plan_runner.execute_plan_tasks(  # noqa: SLF001
        {
            "reasoning": "test",
            "tasks": [
                {
                    "id": "t1",
                    "name": "实现",
                    "description": "实现一个测试任务",
                    "agent": "codex",
                    "depends_on": [],
                }
            ],
        },
        TurnResult(),
        event_sink=sink,
    )

    assert "ok" in out
    current = svc.get(rec.execution_id)
    assert current.tasks[0]["id"] == "t1"
    assert current.tasks[0]["status"] == "completed"
    assert any("COMPLETED" in row["text"] for row in current.logs)


def test_flask_routes_include_envelope(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    runtime.config_path = None
    runtime._inited = False  # noqa: SLF001
    runtime.agent = None
    execution.service = ExecutionService(load_existing=False)

    app = create_flask_app()
    client = app.test_client()

    root = client.get("/").get_json()
    status = client.get("/api/status").get_json()
    chat_status = client.get("/api/chat/status").get_json()
    providers = client.get("/api/providers").get_json()
    openapi = client.get("/api/openapi.json").get_json()
    security = client.get("/api/security").get_json()
    modules = client.get("/api/modules").get_json()

    assert root["ok"] is True
    assert root["data"]["docs"] == "/api/openapi.json"
    assert status["ok"] is True
    assert "detected_agents" in status
    assert chat_status["ok"] is True
    assert "execution_id" in chat_status
    assert providers["ok"] is True
    assert "providers" in providers
    assert openapi["ok"] is True
    assert openapi["data"]["openapi"] == "3.1.0"
    assert "/api/modules" in openapi["data"]["paths"]
    assert security["ok"] is True
    assert security["auth_required"] is False
    assert modules["ok"] is True
    names = {m["name"] for m in modules["data"]["modules"]}
    assert {"config", "providers", "agents", "memory", "conversations", "executions"}.issubset(names)


def test_execution_get_and_cancel_routes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    runtime.config_path = None
    runtime._inited = False  # noqa: SLF001
    runtime.agent = None
    execution.service = ExecutionService(load_existing=False)
    rec = execution.reset("hello", "chat")

    app = create_flask_app()
    client = app.test_client()

    got = client.get(f"/api/executions/{rec.execution_id}").get_json()
    cancelled = client.post(f"/api/executions/{rec.execution_id}/cancel").get_json()

    assert got["ok"] is True
    assert got["execution_id"] == rec.execution_id
    assert cancelled["ok"] is True
    assert execution.service.get(rec.execution_id).cancel_requested is True


def test_security_token_and_csrf_enforced(tmp_path, monkeypatch):
    cfg_path = tmp_path / "local.yaml"
    cfg_path.write_text(
        """
ui:
  auth_token: secret-token
  csrf_enabled: true
""",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    runtime.config_path = str(cfg_path)
    runtime._inited = False  # noqa: SLF001
    runtime.agent = None
    execution.service = ExecutionService(load_existing=False)

    app = create_flask_app()
    client = app.test_client()

    assert client.get("/api/status").status_code == 401
    assert client.get("/api/status?token=secret-token").status_code == 200
    sec = client.get("/api/security", headers={"Authorization": "Bearer secret-token"}).get_json()
    token = sec["csrf_token"]
    assert client.post(
        "/api/session/new",
        headers={"Authorization": "Bearer secret-token"},
        json={},
    ).status_code == 403
    assert client.post(
        "/api/session/new",
        headers={"Authorization": "Bearer secret-token", "X-CSRF-Token": token},
        json={},
    ).status_code == 200


def test_settings_route_validates_values(tmp_path, monkeypatch):
    cfg_path = tmp_path / "local.yaml"
    cfg_path.write_text("ui:\n  csrf_enabled: false\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    runtime.config_path = str(cfg_path)
    runtime._inited = False  # noqa: SLF001
    runtime.agent = None
    execution.service = ExecutionService(load_existing=False)

    app = create_flask_app()
    client = app.test_client()

    bad = client.post("/api/settings", json={"main_backend": "broken"})
    good = client.post("/api/settings", json={"max_concurrency": 4})

    assert bad.status_code == 400
    assert bad.get_json()["error"]["code"] == "invalid_settings"
    assert good.status_code == 200
    assert good.get_json()["changed"]["max_concurrency"] == 4


class FakeTransport:
    def __init__(self):
        self.request = None

    def run(self, request, *, stdin_handle=None, on_chunk=None):
        self.request = request
        if on_chunk:
            on_chunk("hello")
        return TransportResult(returncode=0, stdout='{"result":"ok"}\n', elapsed=0.01)


def test_run_adapter_accepts_transport_abstraction(tmp_path):
    transport = FakeTransport()
    adapter = AgentAdapter(name="claude", command="claude -p {prompt}", cwd=str(tmp_path), timeout=5)

    result = run_adapter(adapter, "hi", transport=transport)

    assert result.success is True
    assert result.summary == "ok"
    assert "claude -p" in transport.request.command


def test_builtin_tool_safety_blocks_outside_path_and_dangerous_command(tmp_path):
    cfg = Config()
    cfg.memory.root = str(tmp_path / "memory")
    ctx = BuiltinToolContext(
        approval=ApprovalPolicy(mode="auto"),
        config=cfg,
        memory=MemoryStore(cfg.memory_root_path),
        plan_mode=False,
        cancel_event=type("Cancel", (), {"is_set": lambda self: False})(),
    )
    tool = BuiltinToolExecutor(ctx)

    outside = tool.read_file("C:\\Windows\\System32\\drivers\\etc\\hosts")
    dangerous = tool.run_command("git reset --hard", "test")

    assert "不在允许的工作目录" in outside
    assert "安全策略拦截" in dangerous
