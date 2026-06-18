# LLCode

LLCode 是一个本地个人 Agent 调度后端。它用 Python 提供 CLI、TUI、Flask API 服务和飞书长连接入口，把本机 `codex` / `claude` / `antigravity` / `opencode` 等子 agent、OpenAI-compatible LLM provider、记忆、审批、会话、运行日志组织成一个可被前端调用的主 Agent 后端。

当前仓库已经移除旧的内置静态前端。`llcode ui` 仍作为兼容命令保留，但现在启动的是本地 Backend API Server；新前端应作为独立工程调用 `/api/*`。

## 快速开始

```powershell
cd F:\llcode

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .[all]

llcode init
llcode check
llcode chat
```

启动本地 API 服务：

```powershell
llcode ui
# 默认: http://127.0.0.1:8765
```

关键接口：

- `GET /`：服务发现，返回版本、OpenAPI 地址和安全配置入口。
- `GET /api/security`：读取 auth/CSRF 策略。
- `GET /api/openapi.json`：读取 API 契约。
- `GET /api/status`：读取 agent、provider、项目和执行状态。
- `POST /api/chat`：启动一次主 Agent 对话执行。
- `GET /api/executions`、`GET /api/executions/<id>`：查看执行历史和详情。

前端设计和 API 接入参考见 [docs/frontend-design-reference.md](docs/frontend-design-reference.md)。

## 核心能力

### 主 Agent

`src/llcode/orchestrator/main_agent.py` 提供主 Agent 编排能力：

- 简单任务可直接调用内置工具：`read_file`、`write_file`、`list_dir`、`run_command`。
- 复杂任务可通过 `dispatch` 或 `plan_tasks` 分派给本地子 agent。
- 支持 OpenAI-compatible LLM function calling。
- 当没有可用远程 provider 时，可回退到本地 `codex`。
- 支持上下文压缩、记忆写入、审批、取消和执行事件回传。

### 子 Agent 与执行

- `src/llcode/agents/detector.py`：检测本机 agent。
- `src/llcode/agents/runner.py`：运行子 agent。
- `src/llcode/agents/transport.py`：抽象 transport，当前默认实现为 subprocess。
- `src/llcode/orchestrator/dag.py`：DAG 依赖、并发、重试和 fallback。
- `src/llcode/orchestrator/plan_runner.py`：主 Agent 的计划执行器，显式接收 `ExecutionEventSink`。

### 后端服务层

`src/llcode/services/` 是稳定后端边界：

- `ConfigService`：配置读取和保存。
- `ProviderService`：provider CRUD、连接测试、激活、key masking。
- `AgentRegistryService`：agent 检测缓存、自定义 agent、profile。
- `ConversationService`：会话和消息 DTO。
- `MemoryService`：记忆 snapshot、召回、流程记忆入口。
- `ExecutionService`：按 `execution_id` 管理执行记录、日志、任务、取消和持久化。
- `ApprovalService`：审批请求 DTO 和处理。
- `FeishuService`：飞书凭证、二维码、桥状态。
- `UsageService`：用量聚合。
- `SecurityService`：Bearer token 与 CSRF 校验。

### API 服务

`src/llcode/ui/server.py` 是 Flask 后端入口，`src/llcode/ui/routes/` 注册 API 路由。返回结构统一为：

```json
{
  "ok": true,
  "data": {},
  "error": null
}
```

为了兼容旧调用方，部分路由仍会把常用字段同步放在顶层，例如 `status`、`execution_id`、`message`。

### 记忆与会话

- `src/llcode/memory/store.py`：L1/L2/L3 记忆，含 hash embedding 召回。
- `src/llcode/memory/procedure.py`：L4 可复用流程记忆。
- `src/llcode/session/store.py`：SQLite/WAL 会话持久化。
- `src/llcode/session/restore.py`：会话恢复上下文。

### 飞书接入

`src/llcode/feishu/bridge.py` 支持自建应用长连接，无需公网 webhook。可用 CLI 写入凭证：

```powershell
llcode feishu set --app-id cli_xxx --app-secret xxx
llcode feishu start
```

API 服务也提供飞书状态、凭证保存、二维码生成、启动/停止和消息模拟接口。

## 命令

| 命令 | 说明 |
| --- | --- |
| `llcode init` | 生成 `config/local.yaml` |
| `llcode check` | 检测本机子 agent |
| `llcode chat` | 进入交互式终端聊天 |
| `llcode run "<task>" --mode plan|build` | 运行计划或构建调度 |
| `llcode models list/add/test/use/remove` | 管理 LLM provider |
| `llcode memory recall/reindex/procedure` | 管理记忆和流程 |
| `llcode feishu set/start/status/qr` | 管理飞书接入 |
| `llcode ui` | 启动本地 API 服务 |
| `llcode start/stop/status` | 管理守护进程 |

## 配置

优先级：环境变量 > `config/local.yaml` > `config/config.example.yaml`。

`config/local.yaml` 不入 git，用来保存 secrets、本地 provider、本地 agent command 和运行偏好。`ui.auth_token` 或环境变量 `LLCODE_UI_TOKEN` 非空时，API 会启用 Bearer token 校验；`ui.csrf_enabled` 打开时，写请求需要 `X-CSRF-Token`。

## 测试

```powershell
pip install -e .[dev]
python -m compileall -q src tests
pytest -q
```

当前后端测试覆盖服务层、API envelope、执行追踪、会话恢复、配置 provider、SSE、流程学习和 transport 抽象。

## 项目结构

```text
F:\llcode
├── config/
│   └── config.example.yaml
├── docs/
│   └── frontend-design-reference.md
├── src/llcode/
│   ├── agents/          # agent 检测、profile、transport、runner
│   ├── feishu/          # 飞书长连接、状态、配对二维码
│   ├── memory/          # L1-L4 记忆
│   ├── orchestrator/    # 主 Agent、DAG、工具、审批、执行后处理
│   ├── services/        # 稳定后端服务层和 DTO
│   ├── session/         # SQLite 会话持久化与恢复
│   ├── ui/              # Flask API server 与 routes
│   ├── cli.py
│   ├── config.py
│   ├── daemon.py
│   ├── daemon_server.py
│   └── tui.py
└── tests/
```
