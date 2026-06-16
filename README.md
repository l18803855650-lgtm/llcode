# LLCode

LLCode 是一个 CLI-first 的个人主 Agent 调度器。它的目标是把你随口说的任务拆成可追踪的计划，按需要派给本机已有的 `codex` / `claude` / `antigravity` / `opencode` 等子 agent，并把每次运行写成可回放的记录和项目记忆。

核心原则：

1. 子 agent 零二次开发：LLCode 只派活、收结果、记账。
2. 先稳定本地闭环：CLI、检测、plan/build、run log、记忆档案优先。
3. 桌面、Graphiti/Letta sleep-time compute 暂缓；本地 Web 控制台和飞书桥先做最小闭环。

## 当前状态

- 已有 `init` / `check` / `run` / `agents list` / `memory recall` / `chat` 子命令。
- `run --mode plan` 只生成计划和事件日志，不调用会改文件的子 agent。
- `run --mode build` 按 DAG 执行子任务，并写入 `data/runs/<run_id>/`。
- 每个项目会在 `data/memory/projects/<project>/` 下生成 `PROFILE.md`、`decisions.md`、`episodic.jsonl`、`semantic.jsonl`。
- `zcode` 当前按 desktop-only warning 处理，默认不进入可派活候选。
- 已有 `llcode ui` 本地控制台，默认走飞书官方扫码创建/授权个人应用；扫码成功后自动写入本机配置，再启动长连接。

## 快速开始

```powershell
cd F:\llcode

# 安装运行依赖。需要飞书扫码 UI 时安装 all 或 ui extra。
python -m venv .venv
.\.venv\Scripts\activate
pip install -e .[all]

# 生成本地配置，不会写真实密钥
llcode init

# 检测本机 agent
llcode check
llcode check --json

# 只规划，不执行子 agent
llcode run "分析这个项目下一步怎么做" --mode plan --project llcode

# 执行 build 闭环
llcode run "用 fake runner 或真实 agent 做一个小任务" --mode build --project llcode

# 查看 agent 和记忆
llcode agents list
llcode memory recall "llcode" --project llcode

# 启动本地 Web 控制台
llcode ui
```

## CLI 命令

```text
llcode init [--force]
llcode check [--json]
llcode run "任务" --mode plan|build --project NAME
llcode agents list [--json]
llcode memory recall "关键词" --project NAME
llcode chat ["消息"]
llcode ui
```

`chat` 是旧式主 Agent 对话入口，需要 `config/local.yaml` 或环境变量里有真实 LLM key。`run --mode plan` 不需要真实 key。

## 本地控制台与飞书

启动：

```powershell
llcode ui
```

默认地址是 `http://127.0.0.1:8765`。页面里可以：

- 一键生成“飞书扫码接入”二维码。扫码成功后，飞书会返回 `client_id/client_secret`，LLCode 自动写入 `config/local.yaml`。
- 在已经接入后生成用户授权二维码，或启动/停止飞书长连接。
- 启动/停止飞书长连接。
- 查看最近事件、错误和连接状态。
- 用“模拟一条消息”把文本送进 LLCode 主 Agent，验证本地链路。

一般用户不需要先手动填写 `app_id/app_secret`；手填表单只作为开发者兜底，用于接入已有自建应用或企业禁用扫码创建应用的情况。飞书开放平台侧仍需要把机器人发布/安装到可用范围，并给机器人开通消息事件与发送消息权限。长连接模式不需要公网 webhook。

## 运行记录

每次 `llcode run` 会生成：

```text
data/runs/<run_id>/
├── plan.json
├── events.jsonl
└── summary.md
```

`events.jsonl` 的事件类型固定为 `started`、`output`、`completed`、`failed`、`skipped`，后续桌面 UI/WebSocket 直接读取这条事件流。

## Windows 注意事项

- PowerShell 中文输出建议设置 UTF-8：`$env:PYTHONIOENCODING='utf-8'`。
- npm 全局命令通常是 `.CMD` shim，检测和调用统一走 `shell=True`。
- `config/local.yaml` 不入库，请只放占位符或自己的真实密钥。
- 如果某个 agent 的 CLI 参数和默认模板不同，在 `config/local.yaml` 的 `agents.<name>.command` 覆盖。

## 测试

```powershell
pip install -e .[dev]
pytest -q
python -m compileall -q src tests
```

## 后续路线

- v0.2：稳定 CLI-first 本地闭环、run log、项目记忆、测试。
- v0.3：更强的 LLM 规划、共享工件区、失败重试策略。
- v0.4：更完整的桌面实时面板。
- v0.5：飞书扫码接入、通道权限、安装指引和生产化稳定性。
- v0.6+：Letta / Graphiti / sleep-time compute 深层记忆。
