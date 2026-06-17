# LLCode — 完整产品规划 (v0.3 → v1.0)

> 基于 F:\llcode 源码 (189 测试/10 commits) + OpenClaw / Crush(OpenCode) / Claude Code 调研。
> 日期: 2026-06-17 | 状态: v0.4 (8/10 功能完成)

---

## 1. 三句话讲清 LLCode

**① LLCode 是多个 AI 的调度器**
不是只用一个大模型，而是把任务拆开派给最适合的子 AI：
codex 写代码、claude 做架构、antigravity 画 UI。**这是跟所有竞品最根本的区别。**

**② LLCode 有系统化的五层记忆**
聊过的、做过的、会做的都存着，跨项目、跨会话不丢失。零依赖向量检索。

**③ LLCode 通过飞书给你干活**
手机发消息/截图/文件/语音过去，AI 就在你电脑上执行，结果回飞书。

---

## 2. 我们 vs 行业参考

### OpenClaw 🦞 — "个人 AI 助理的操作系统"

| 维度 | OpenClaw | LLCode | 判断 |
|------|----------|--------|------|
| 消息通道 | 20+ (微信/飞书/Slack…) | 飞书(深度) | 非核心，暂不追 |
| Agent 架构 | 1个核心 agent | **N个分工协作** | **我们强** |
| 记忆 | 文件注入 | **五层+向量检索** | **我们强** |
| 扩展 | Skills (SKILL.md) | L4 程序记忆(计划中) | 我们要做 |
| 安全 | DM配对+沙箱 | ⛔ 无 | 我们要补 |
| 语音/Canvas | ✅ | ⛔ | 非核心，延后 |

### Crush (原 OpenCode) 💥 — "终端里的 AI 程序员"

| 维度 | Crush | LLCode | 判断 |
|------|-------|--------|------|
| 交互 | **TUI (Bubble Tea)** | CLI + Web + Feishu | 方向不同 |
| 工具集 | 文件/搜索/git/MCP | 全靠子Agent | 暂够用 |
| 权限模型 | **allow/session/deny** | ⛔ 无 | **我们要补** |
| 会话管理 | **SQLite 存档/恢复** | ⛔ 无 | **我们要补** |
| MCP | ✅ | ⛔ | 等需要时再上 |
| 任务编排 | 线性对话 | **DAG 并行/串行/重试** | **我们强** |

### 核心结论

```
别人有的 (我们应该补):
  ⬜ 权限审批系统     ← P0
  ⬜ 会话持久化        ← P1
  ⬜ L4 程序记忆      ← P0 (已在路线图中)
  ⬜ 桌面打包          ← P1

我们有的 (别人没有, 这是护城河):
  ✅ 多 Agent 调度 + DAG 编排
  ✅ 五层记忆 + 向量检索
  ✅ 飞书深度集成 (文字/文件/图片/音频/视频)
  ✅ LLM 智能任务拆解 + 自动 Refine
  ✅ 失败重试 + 自动换 Agent
```

> **我们的护城河不在通道数量或 TUI 好看, 在多 Agent 调度 + 记忆系统。**

---

## 3. 架构总览 (当前)

```
┌──────────────────────────────────────────────────────┐
│              Feishu  │  CLI  │  Web UI                 │
├──────────────────────┴──────┴────────────────────────┤
│              MainAgent (调度大脑)                      │
│  TOOLS: reply / dispatch / plan_tasks / remember      │
│  两阶段规划 Draft→Refine + 规则检查                    │
│  L2/L3 向量召回注入                                     │
├─────────┬─────────┬──────────┬──────────┬─────────────┤
│ Codex   │ Claude  │ ZCode    │ Agy      │ OpenCode    │
│(工程实现) │(架构评审) │(规划本地) │(前端创意) │(第三方适配)    │
├─────────┴─────────┴──────────┴──────────┴─────────────┤
│           DAG 执行引擎 (并行/串行/重试/换人)             │
├─────────┬─────────┬──────────┬──────────┬─────────────┤
│ L1 Core │ L2 Epi  │ L3 Sem   │ L4 Proc  │ (L4 未实现) │
│工作记忆  │ 情景事件  │ 语义事实   │ 可复用流程 │             │
│         │ 向量检索  │ 向量检索   │ (计划中)   │             │
└─────────┴─────────┴──────────┴──────────┴─────────────┘
```

---

## 4. 完整产品路线图

### ✅ v0.3 — 基础能力 (已交付)
- 多 LLM 提供商 + 连接测试
- 上下文压缩 (tiktoken + LLM 摘要 + 截断)
- 飞书文件收发 (图片/文件/音频/视频)
- Daemon 模式 (start/stop/status)

### ✅ v0.4 — 调度引擎 (已交付)
- DAG 失败重试 + 换 Agent (15 测试)
- LLM 智能任务拆解 Draft→Refine (30 测试)
- 向量检索替代关键词 (41 测试)

### ▶️ v0.5 — 完整产品体验 (当前任务)

#### 9. L4 程序记忆 (3-4 天) ⭐ P0

**做什么**：把"怎么做一件事"的流程存下来，下次自动匹配和执行。对标 OpenClaw Skills。

**新增文件**：

| 文件 | 说明 |
|------|------|
| `src/llcode/memory/procedure.py` | Procedure + ProcedureStep 模型, 存储(JSONL) + 执行(DAG) |
| `src/llcode/memory/store.py` | 加 `ProcedureStore` 集成 |
| `src/llcode/orchestrator/main_agent.py` | 自动匹配触发 → 建议执行 |
| `src/llcode/cli.py` | `llcode procedure add\|list\|show\|run` |
| `tests/test_procedure.py` | 15-20 测试 |

**设计要点**：
- 存储格式：markdown（人类可读写） + index.jsonl（快速检索）
- 触发：收到用户请求 → 向量匹配 procedure（阈值 0.5+）→ 自动建议
- 执行：procedure steps → SubTask → DAG
- 学习：多步任务成功后主动问"要不要存成流程"

#### 10. 权限审批系统 (2 天) ⭐ P0

**做什么**：让用户控制子 Agent 能不能执行命令。参考 Crush 的 allow/deny/allow-session。

**新增文件**：

| 文件 | 说明 |
|------|------|
| `src/llcode/orchestrator/approval.py` | ApprovalPolicy, approve/reject |
| `src/llcode/config.py` | 加 `approval_mode` |
| `src/llcode/orchestrator/dag.py` | 执行前检查权限 |
| `src/llcode/agents/runner.py` | 根据权限模式构造命令参数 |
| `tests/test_approval.py` | 10-15 测试 |

**三种模式**：
- `auto`（默认）：读操作放行，写操作弹审批
- `on_write`：任何文件修改弹审批
- `always`：每一步都弹

---

### ▶️ v0.6 — 体验完整化

#### 11. 会话持久化 (2 天) P1

| 文件 | 说明 |
|------|------|
| `src/llcode/session.py` | 新建：SQLite 持久会话 |
| `src/llcode/orchestrator/main_agent.py` | 粘合 Session |
| `src/llcode/cli.py` | `llcode session list\|show\|delete`, `chat --resume` |
| `tests/test_session.py` | 10 测试 |

#### 12. 桌面打包 (2-3 天) P1

| 文件 | 说明 |
|------|------|
| `llcode.spec` | PyInstaller 打包配置 |
| `scripts/build.bat` | 构建脚本 |
| `launcher.py` | 启动入口：一键打开 Web UI |
| `pyproject.toml` | 加 pyinstaller 依赖 |

---

### ▶️ v0.7 — 增强

#### 13. Git 感知 (2 天) P2
- 子 Agent 干活时自动知道 git diff/staging
- 自动生成 commit message

#### 14. 文件工具精细化 (2 天) P2
- 给子 Agent 更精确的文件操作能力（read/write/edit 块级）

#### 15. 飞书内审批 (1 天) P2
- 在飞书里也能 approve/reject 命令
- 飞书推送执行进度卡片

---

### ▶️ v1.x — 未来

| 功能 | 条件 | 说明 |
|------|------|------|
| 更多消息通道 | 用户需求驱动 | 微信 / Telegram / Slack 按需 |
| MCP 协议 | 子 Agent 工具不够时 | 让 Agent 自己扩展工具 |
| TUI 终端 | 团队扩大后 | Bubble Tea 键盘驱动体验 |
| 睡眠整理 | L2→L3 自动提炼 | 需要后台定时任务 |
| 项目看板 | 用户需求驱动 | DAG 执行进度可视化 |

---

## 5. 优先级总表

```
v0.5 ─────────────────────────────────────
  P0  L4 程序记忆            ← 3-4 天 👈 下一件
  P0  权限审批系统            ← 2 天

v0.6 ─────────────────────────────────────
  P1  会话持久化              ← 2 天
  P1  桌面打包                ← 2-3 天

v0.7 ─────────────────────────────────────
  P2  Git 感知                ← 2 天
  P2  文件工具精细化           ← 2 天
  P2  飞书内审批响应           ← 1 天

v1.x ─────────────────────────────────────
  P3  更多消息通道 / MCP / TUI / 睡眠整理 / 看板
```

---

## 6. 执行顺序（严格按此）

```
Step 1: L4 程序记忆      → procedure.py + CRUD + CLI + 测试
Step 2: 权限审批系统      → approval.py + DAG 集成 + 测试
         同时提交 v0.5
Step 3: 会话持久化        → session.py + MainAgent 粘合 + 测试
Step 4: 桌面打包          → PyInstaller + launcher + 文档
         同时提交 v0.6
Step 5: 按需增强          → Git / 文件工具 / 飞书审批
         发布 v1.0
```

**每个 Step 完成后：全量测试 → 提交 → 汇报，确认后再继续。**