# LLCode

> 本地个人 Agent 调度后端 · 把本机已有的 AI 编程工具串起来用

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org)
[![Status](https://img.shields.io/badge/status-experimental-orange.svg)]()

---

## 这是什么

**LLCode** 是一个跑在你电脑上的「主 Agent」后端。它把：

- 本机已经装好的子 agent：`codex` / `claude` / `antigravity` / `opencode`
- 任意 OpenAI-compatible 的 LLM provider（智谱 / DeepSeek / OpenAI / OpenRouter / 火山引擎 …）
- 记忆、审批、会话、执行日志

整合成一个**可被前端 / TUI / 飞书机器人调用的统一后端**，对外暴露 REST API（默认 `http://127.0.0.1:8765`）。

简单说：**你已经有 codex/claude 这些命令行 agent，LLCode 让它们可以被一个「主 agent」统一调度——拆任务、并行跑、失败重试、写记忆、要审批，然后把结果回传给你的前端或 IM。**

---

## 目标

1. **让本地 AI 编程工具协同工作** —— 别再开 N 个终端切来切去
2. **数据留本地** —— 记忆、会话、API key 都在你机器上，不上云
3. **后端稳定，前端可换** —— 后端是稳定边界，前端可以是 TUI、Electron、移动端，甚至 IM 机器人
4. **接近「个人版 WorkBuddy」** —— 多 agent 调度 + 长期记忆 + 审批 + 多入口

---

## 核心功能

### 主 Agent（编排器）
- OpenAI-compatible function calling
- 简单任务直接调内置工具：`read_file` / `write_file` / `list_dir` / `run_command`
- 复杂任务通过 `dispatch` 或 `plan_tasks` 分派给本机子 agent
- 上下文压缩、记忆写入、审批拦截、取消、事件回传
- 没有远程 LLM 时可回退到本地 `codex`

### 子 Agent 调度
- `agents/detector.py` 自动检测本机有哪些 agent
- `agents/runner.py` + `agents/transport.py` 抽象 transport 层（当前默认 subprocess，预留 HTTP/MCP/SDK 入口）
- `orchestrator/dag.py` 提供 DAG 依赖、并发上限、失败重试、fallback 换 agent

### 4 层记忆
- **L1** 短期：当前会话上下文
- **L2** 中期：会话级别压缩摘要
- **L3** 长期：项目维度持久化（hash embedding 召回）
- **L4** 程序记忆（procedure）：可复用的工作流

### 会话持久化
- SQLite + WAL，按 `conversation_id` 存消息
- 支持会话恢复、列表、详情、删除

### Provider 管理
- 多 provider CRUD、激活切换、连接测试
- API key 自动 mask 不外露
- 支持 reasoning effort 等高级参数

### API 服务层
- Flask 提供 REST API，统一 envelope `{ok, data, error}`
- 可选 Bearer token + CSRF 防护
- SSE 推送执行事件

### 飞书接入
- 自建应用 + 长连接，**无需公网 webhook**
- 扫码配对、状态查询、消息桥接
- 让你的飞书机器人就是 LLCode 的入口

### 入口
- `llcode chat` —— 终端 TUI（仿 codex CLI 风格）
- `llcode ui` —— 启动 API 服务，等前端来调
- `llcode start / stop / status` —— 守护进程模式
- `llcode feishu start` —— 飞书机器人模式

---

## 技术栈

- **Python 3.11+**，依赖：`flask` / `requests` / `pyyaml` / `sqlite3` / `prompt-toolkit`
- **数据库**：SQLite（会话）+ JSONL（执行记录）+ JSON（记忆）
- **LLM**：OpenAI-compatible HTTP API
- **测试**：`pytest`，23 个测试模块，覆盖服务层、API、执行追踪、会话恢复、SSE、procedure、transport

---

## 快速开始

### ⭐ 一键安装（推荐）

**Linux / macOS：**
```bash
curl -fsSL https://raw.githubusercontent.com/l18803855650-lgtm/llcode/main/install.sh | bash
```

**Windows PowerShell：**
```powershell
irm https://raw.githubusercontent.com/l18803855650-lgtm/llcode/main/install.ps1 | iex
```

脚本会自动：
1. 检测 Python ≥ 3.11
2. 在 `~/.llcode/` 创建独立 venv（不污染系统）
3. 克隆仓库到 `~/.llcode/repo`
4. 装所有依赖
5. 把 `llcode` 命令软链到 `~/.local/bin/`
6. 跑一次 `llcode doctor` 体检
7. 进入 `llcode init --wizard` 交互式向导，引导你填 LLM provider 和 API key

装完直接 `llcode chat` 就能用。

**升级**：
```bash
llcode upgrade   # 自动 git pull + pip 重装
```

**卸载**：
```bash
# Linux / macOS
rm -rf ~/.llcode && rm -f ~/.local/bin/llcode

# Windows
Remove-Item -Recurse $HOME\.llcode; Remove-Item $HOME\.local\bin\llcode.cmd
```

### 手动安装（开发者）

```bash
git clone https://github.com/l18803855650-lgtm/llcode.git
cd llcode

# 1. 装依赖
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\Activate.ps1
pip install -e .[all]

# 2. 初始化（推荐用 --wizard 进入交互向导）
llcode init --wizard

# 3. 检查本机有哪些子 agent 可用
llcode check

# 4. 一键体检
llcode doctor

# 5. 进 TUI 聊天
llcode chat

# 或启动 API 服务（默认 http://127.0.0.1:8765）
llcode ui
```

> ⚠️ `config/local.yaml` 已被 `.gitignore` 排除。**任何包含真实 API key 的文件都不要提交进仓库。**

---

## API 速览

```
GET  /                            # 服务发现
GET  /api/security                # 安全策略
GET  /api/openapi.json            # API 契约
GET  /api/status                  # agent / provider / 项目状态
POST /api/chat                    # 启动一次主 Agent 对话
GET  /api/executions              # 执行历史列表
GET  /api/executions/<id>         # 执行详情
POST /api/executions/<id>/cancel  # 取消执行
```

详细字段见 [`docs/frontend-design-reference.md`](docs/frontend-design-reference.md)。

---

## 项目结构

```
llcode/
├── config/
│   ├── config.example.yaml     # 配置模板（入仓）
│   └── local.yaml              # 你的本地配置（不入仓）
├── docs/
│   └── frontend-design-reference.md
├── src/llcode/
│   ├── agents/                 # 子 agent 检测 / 运行 / transport
│   ├── feishu/                 # 飞书长连接桥
│   ├── memory/                 # L1-L4 记忆
│   ├── orchestrator/           # 主 Agent / DAG / 内置工具 / 审批
│   ├── services/               # 稳定服务层 + DTO
│   ├── session/                # SQLite 会话持久化
│   ├── ui/                     # Flask API server + routes
│   ├── cli.py                  # 命令行入口
│   ├── tui.py                  # 终端 UI
│   ├── daemon.py
│   └── config.py
├── tests/                      # 23 个 pytest 模块
├── frontend/                   # 临时简陋前端（见下文）
├── pyproject.toml
└── LICENSE
```

---

## ⚠️ 已知问题（这是早期实验项目，请如实预期）

### 🐛 Bug / 不稳定项

1. **`agents/runner.py` 的 antigravity（`agy`）headless 模式不稳** —— v2 起 headless 偶发卡死，建议优先用 `codex` / `claude`
2. **执行中心目前不支持队列** —— 一个执行还没结束时，第二个 `/api/chat` 会被直接拒绝（已列入 PLAN.md 下一步优化）
3. **审批系统是 class-level hook** —— 多前端客户端并发看同一审批队列时会互相干扰，需要重构为 instance-level manager
4. **取消信号细化不到子任务** —— `POST /executions/<id>/cancel` 只能终止主 Agent 本轮，已经分派出去的 subprocess 子 agent 不一定能立刻收到 SIGTERM
5. **OpenAPI 是手写轻量版** —— 和 DTO 的真实字段未必完全对齐，前端基于此生成 TypeScript 类型可能有偏差
6. **配置迁移机制缺失** —— 旧版 `local.yaml` 缺字段时偶发报错，目前只能手工对照 `config.example.yaml` 补
7. **记忆 hash embedding 是占位实现** —— 不是真正的语义向量，召回质量有限；后续应接 `bge-small` 或类似真实嵌入
8. **审批模式 `auto` 的判定边界粗糙** —— 「读放行 / 写审批」对部分边界命令（如 `git`、`pip install`）的归类不够准确
9. **`llcode ui` 启动后没有对应的现代前端** —— 见下方说明

### 🎨 前端非常简陋

仓库根目录的 `frontend/` 是一份**临时验证用的最小前端**：

- 纯原生 HTML + CSS + JS（**未工程化**，没有构建步骤、没有打包、没有依赖管理）
- UI 极其朴素，主要为了「跑通 API → 看到东西」，不是产品形态
- 没有响应式适配、没有暗黑模式、没有错误边界、没有 loading 骨架屏
- 不是最终前端方案

**正确的前端方向**（在 PLAN.md 中已规划，欢迎贡献）：
- 独立成一个工程，使用 Vue / React / Solid 等现代框架
- 通过 `/api/openapi.json` 生成 TypeScript 类型
- 只依赖 API envelope、DTO、SSE，不依赖任何后端模板
- 可同时支持 Web、Electron、移动端

如果你想替换前端：保持当前 API 契约不变即可，前端工程随便选。

### 🧪 测试覆盖率

服务层、API envelope、执行追踪、会话恢复、SSE、procedure、transport 都有测试，但：

- 子 agent 实际调用的端到端测试**依赖本机有 `codex`/`claude`**，CI 跑不动
- 飞书桥的真实长连接测试**没有 mock**
- 没有性能 / 压测基线

---

## 开发与测试

```bash
pip install -e .[dev]
python -m compileall -q src tests
pytest -q
```

涉及 API 或执行中心改动时，建议手动验证：

- `GET /` 服务发现 JSON
- `GET /api/openapi.json` 契约
- `POST /api/chat` 返回 `execution_id`
- `GET /api/executions/<id>` 可查
- `POST /api/executions/<id>/cancel` 只取消目标 execution
- `GET /api/security` 在启用 token / CSRF 后行为正确

---

## 路线图

完整版见 [`PLAN.md`](PLAN.md)。简化清单：

- [ ] API schema 强化（写接口 schema + 错误码枚举 + 完整 OpenAPI）
- [ ] 执行队列、子任务级取消、记录归档
- [ ] 审批 instance-level manager（多客户端并发安全）
- [ ] Memory / Procedure 完整 REST API
- [ ] subprocess transport 单测加强 + HTTP / MCP / SDK transport
- [ ] 配置迁移机制
- [ ] 独立现代前端工程（替换简陋的 `frontend/`）
- [ ] 真实语义
 嵌入替换 hash embedding

---

## 贡献

这是个早期项目，欢迎以下方式参与：

- **报 bug**：开 Issue，附复现步骤、日志、`config.example.yaml` 截图（务必脱敏 API key）
- **PR**：先开 Issue 讨论方向；小改动直接 PR
- **替换前端**：保持 API 契约即可，前端工程随你定
- **加 transport**：HTTP / MCP / SDK 三类入口已经预留，可以直接实现

### 提交规范

简化版 Conventional Commits：

```
feat(orchestrator): 增加执行队列
fix(approval): 修复并发审批互相干扰
refactor(memory): 抽离 procedure 接口
docs(readme): 补全已知 bug 列表
test(transport): 增加 subprocess 超时单测
```

---

## License

[MIT](LICENSE) © 2026 LLCode Contributors

---

## 免责声明

- 本项目是**早期实验性**项目，**不建议在生产环境使用**
- 涉及 LLM 调用，**API key、调用费用由你自己负责**
- 涉及命令执行，**审批模式默认偏严，但仍请审视即将执行的命令**
- 数据保存在你本机，**请自行备份重要会话和记忆**
