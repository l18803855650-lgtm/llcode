# LLCode — 个人主 Agent 调度系统 方案 v2

> 一句话：一个常驻的"主 Agent"，通过飞书（或桌面）和你对话，把你随口说的需求**合理分工**给你电脑上已有的 codex / claude / zcode / antigravity（它们自带的 MCP / skill / plugin 全部复用，不二次开发），并把每个项目的记忆**像人一样长期沉淀**，很久以后还能"想起来"。

**v2 新增（本轮重点）**：
- 应用启动**自动检测**本机已装的 agent（codex/claude/zcode/antigravity/...）
- 每个大项目有**双模式**角色指定：主 agent 自动分配，或你手动指派
- 任务执行支持**并行**与**串行**编排，子 agent 之间可串联协作
- 实时**查看**每个子 agent 在干什么（流式输出面板）
- 记忆机制按 GitHub 最新开源（Letta sleep-time compute + Graphiti 时间图谱）**深化重设计**

---

## 0. 核心原则（所有决策服从这三条）

1. **子 agent 零二次开发**：codex / claude / zcode / antigravity 自带 MCP / skill / plugin，主 agent 只"派活 + 收结果 + 记账"，绝不替它们干活。
2. **记忆是灵魂**：一套独立、可生长、可遗忘、可检索的记忆系统。目标"半年后还能想起来这个项目当时为什么这么干"。
3. **主 agent 越薄越好**：它只是"调度员 + 记账员"，自身尽量无状态，状态全沉淀在记忆层。

---

## 1. 已核实的本机环境（Phase 0 实测）

| Agent | 命令 | 版本 | 状态 | 备注 |
|---|---|---|---|---|
| codex | `codex` | 0.124.0 | ✅ 在 PATH | 支持作 MCP server（OpenAI 官方），可长连接复用 |
| claude | `claude` | 2.1.90 | ✅ 在 PATH | Agent SDK 原生支持 subagent 并行/串行 + hooks |
| zcode | `zcode` | - | ✅ 在 PATH | `--print` 非交互模式 |
| antigravity | `agy` | - | ⚠️ 未在 PATH | 装于 `C:\Users\llx\AppData\Local\Programs\Antigravity IDE`；`agy -p` 非交互，**但 Antigravity 2 headless 输出捕获可能有坑，需适配** |

**关键技术红利（已核实，省大量自造工作）**：
- **codex 可作为 MCP server**（[OpenAI 官方指南](https://developers.openai.com/codex/guides/agents-sdk)）：跨 agent 轮次保持存活，不必每次 spawn。
- **Claude Agent SDK**：原生 [subagents 并行/串行](https://code.claude.com/docs/en/agent-sdk/subagents) + [hooks 实时拦截输出](https://www.mindstudio.ai/blog/claude-code-agent-teams-parallel-shared-task-list)——监控面板可复用其事件流。
- **Letta sleep-time compute**（[官方](https://www.letta.com/blog/sleep-time-compute)）：后台 agent 异步整理记忆，不阻塞主对话。正是"睡眠整理记忆"的现成实现。

---

## 2. 总体架构

```
┌──────────────────────────────────────────────────────────┐
│  你 → 飞书消息 / 桌面 app 打字                              │
└──────────────────────────┬───────────────────────────────┘
                           │
┌──────────────────────────▼───────────────────────────────┐
│  桌面应用 (Electron + React)                               │
│   ├─ 启动时: 自动检测本机 agent（§6）                       │
│   ├─ 聊天 UI（始终只跟主 agent 对话）                       │
│   ├─ 模式开关: [自动分工] / [手动指派]（§7.2）              │
│   ├─ 编排开关: [并行] / [串行]（§7.3）                      │
│   ├─ 子 agent 实时面板（流式输出，§8）                      │
│   └─ 记忆查看器（看/改/删，§5.6）                           │
└──────────────────────────┬───────────────────────────────┘
                           │ 本地 HTTP / WebSocket
┌──────────────────────────▼───────────────────────────────┐
│  主 Agent (薄调度层, 基于 Letta)                            │
│   ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌──────────┐  │
│   │记忆召回   │→│意图理解   │→│分工决策    │→│结果收口   │  │
│   │(§5.4)    │  │          │  │(§7)       │  │写回记忆   │  │
│   └──────────┘  └──────────┘  └────┬─────┘  └──────────┘  │
│                                   │ tool call              │
│        ┌─────────┬────────────────┼───────────┬─────────┐  │
│        ▼         ▼                ▼           ▼         ▼  │
│   ┌────────┐┌────────┐    ┌──────────┐┌──────────┐┌──────┐│
│   │ codex  ││ claude │    │  zcode   ││antigravity││ 记忆  ││
│   │ runner ││ runner │    │  runner  ││  runner   ││ store ││
│   │(MCP)   ││(SDK)   │    │(subproc) ││(subproc)  ││      ││
│   └────┬───┘└───┬────┘    └────┬─────┘└─────┬────┘└──────┘│
│        │        │              │            │       ▲      │
│        └────────┴──────────────┴────────────┘       │      │
│            (子 agent 原样调用,自带 MCP/skill/plugin)  │      │
│                                                      │      │
│   ┌──────────────────────────────────────────────────┴───┐  │
│   │  Sleep-time Agent (后台, 异步)                         │  │
│   │  · 主 agent 闲时/定时,整理记忆(§5.5)                    │  │
│   │  · L2→L3 提炼 / 去重合并 / 遗忘降权                     │  │
│   └──────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────┘
```

**两个关键后台进程**：主 agent（前台调度）+ sleep-time agent（后台整理记忆，互不阻塞）。

---

## 3. 技术选型（每项含核心理由 + 退路）

| 层 | 选型 | 理由 | 退路 |
|---|---|---|---|
| 主 Agent 大脑 + 记忆 | **Letta** | Core/Archival/Recall 三层 + sleep-time compute（记忆白送），[论文+开源](https://github.com/letta-ai/letta) | 自建 §5 记忆层 + 直连 LLM API |
| codex 接入 | **codex as MCP server** | OpenAI 官方，跨轮长连接 | subprocess spawn `codex exec` |
| claude 接入 | **Claude Agent SDK** | 原生 subagent + hooks + 流式 | subprocess spawn `claude -p` |
| zcode 接入 | subprocess `zcode --print` | 简单稳定 | - |
| antigravity 接入 | subprocess `agy -p`（适配 headless） | 装了就用 | GUI 自动化兜底 |
| 时间图谱记忆 | **Graphiti**（[Zep 开源](https://github.com/getzep/graphiti)） | 时序知识图谱，[arXiv 论文](https://arxiv.org/html/2501.13956v1)证明优于 MemGPT | Mem0 |
| 桌面壳 | **Electron + React** | 生态最大，飞书 JSSDK/托盘/WebView 成熟 | Tauri |
| 飞书通道 | 飞书自建应用 + 事件订阅 + OAuth 扫码 | 官方稳定，发图发文件 | 桌面对话降级 |
| 守护 | PM2 + Letta server 自带进程 | 开机自启、崩溃重启 | systemd/manual |

---

## 4. 【核心一】主 Agent 的合理分工调度（§7 详述）

### 4.1 每个子 agent 一张能力画像卡

```yaml
agent: codex
strength: 代码生成、重构、补测试
weakness: 不擅长开放设计讨论、UI 审美
best_for: ["需求明确→产出代码", "改具体功能", "补单测"]
avoid_for: ["架构选型", "发散产品决策"]
needs_explicit_prompt: true   # 必须给清晰任务
```

| 子 agent | 定位 | 最适合 |
|---|---|---|
| **codex** | 工程实现者 | 需求明确→代码、改 bug、补测试、重构 |
| **claude** | 思考者/通才 | 架构、方案评审、复杂推理、文档、长上下文 |
| **zcode** | 规划者/本地通 | 任务拆解、本地环境操作、你熟悉的工具链 |
| **antigravity** | 前端/创意 | UI/UX、可视化、需要"看"的产出 |

### 4.2 三步决策法（主 agent 每次思考都走）

1. **意图分类**：闲聊/单一明确任务/复合任务/续接旧任务
2. **任务拆解**（仅复合任务）：拆成带依赖的子任务列表，每个标注"建议谁做"
3. **派活 + 收口**：无依赖的并行，主 agent 只收**结构化摘要**（产出清单+结论+成败），最后做人类能懂的汇总并写记忆

### 4.3 调度员硬规则（写进系统提示）

1. 不碰代码（纯讨论）→ claude/zcode，**绝不**派 codex
2. 需求模糊 → 先派"思考者"出方案，再派"实现者"，**不让 codex 自由发挥**
3. 一个子任务只给一个子 agent（避免改同文件冲突）
4. 能并行就并行
5. 子 agent 之间**不直接对话**，所有协作经主 agent 中转
6. 失败先重试（换更明确 prompt）→ 换子 agent → 最后才问你
7. 超时主动中断并报进度，不闷头跑
8. 每次派活**先说一句理由**给你看，你能纠正 → 它能学习

---

## 5. 【灵魂】像人一样的持久记忆（v2 深化，基于已核实开源）

### 5.1 设计依据：人脑五层 + 已核实开源映射

| 人脑记忆类型 | LLCode 对应 | 开源实现来源 |
|---|---|---|
| 工作记忆（短期/当前任务） | **Core Memory**（in-context 块） | [Letta Core Memory](https://docs.letta.com/guides/ade/core-memory/) |
| 情景记忆（带时间事件） | **Episodic** + 时序知识图谱 | [Graphiti](https://github.com/getzep/graphiti) |
| 语义记忆（抽象事实/偏好） | **Archival Memory**（向量+三元组） | Letta Archival |
| 程序记忆（怎么做某类事） | **Procedural**（可复用流程文档） | 自建 procedures.md |
| 遗忘与强化 | 时间衰减 + 反思 | Letta sleep-time compute |

### 5.2 记忆分层架构（v2 细化）

```
L1  Core Memory（工作记忆）—— 始终在主 agent 上下文里，容量小
    · 当前项目 PROFILE + 你的核心偏好 + 正在进行的任务状态
    · Letta memory block，主 agent 可自我编辑
    
L2  Episodic（情景记忆）—— 每次重要交互存一条事件
    · 字段: 时间戳 / 项目 / 参与者(agent+你) / 做了什么 / 结果 / 你的原话
    · 双索引: 向量(语义) + Graphiti 时序图谱(谁→做了什么→对谁,带有效期)
    · 例: {2026-06-16 14:30, llcode, [你,claude], "定下用Letta做主agent", 成功}
    
L3  Archival/Semantic（语义记忆）—— 从 L2 提炼的稳定事实
    · 三元组式 (主体-关系-客体) + 置信度 + 来源事件ID + 有效期
    · 例: (用户)-[偏好]->(TypeScript, 置信0.9, 来源=E42, 永久)
    ·         (llcode项目)-[技术栈]->(Letta+Electron, 来源=E42)
    
L4  Procedural（程序记忆）—— 可复用操作手册
    · 例: "新建项目标准流程" = [建目录/初始化/配git/...]
    · 主 agent 遇到类似任务先查这里
    
跨层搬运 = Sleep-time Compute（见 5.5）
```

### 5.3 为什么用 Graphiti（时序知识图谱）做 L2/L3

[arXiv 论文](https://arxiv.org/html/2501.13956v1)实证：Graphiti 在 Deep Memory Retrieval 基准**优于 MemGPT**。它的核心价值是**带时间**：
- 普通 RAG：只能按语义相似度找记忆，分不清"去年的偏好"和"今天的偏好"
- Graphiti：每条关系有**有效期**，能回答"用户**现在**偏好什么"（覆盖旧的）
- 这正是"半年后还能想起来 + 不会记过时的东西"的关键

### 5.4 召回机制（每次对话前的"回忆"）

主 agent 收到你消息时，**先召回再决策**（多路并行，取并集重排）：

1. **项目识别**：从话里认出是哪个项目（llcode？某旧项目？）
2. **多路召回**：
   - 语义向量检索 L2/L3（找最相似的几条）
   - 项目过滤（把这个项目所有 L3 核心事实全捞）
   - Graphiti 时序查询（取**当前有效**的关系，过滤掉过期的）
   - 时间衰减（近期权重高，但项目核心事实永不过期）
3. **注入**：拼成"背景资料"塞进主 agent 系统提示
   > 【关于 llcode，我记得】你用 Windows；主 agent 用 Letta；飞书 webhook 已调通；你偏好简洁。【相关历史】2026-06-16 你定下用 Letta...
4. **决策**：带着背景理解新消息

### 5.5 Sleep-time Compute —— "睡眠整理记忆"（v2 关键升级）

这是 v1 没有的、本次重点深化的机制。[Letta sleep-time compute](https://www.letta.com/blog/sleep-time-compute) 让一个**独立的后台 agent**在主 agent 空闲时异步整理记忆，**不阻塞你对话**：

- **触发**：主 agent 空闲 N 秒 / 一个项目会话结束 / 每天定时
- **动作**（后台 sleep-time agent 执行）：
  1. **提炼**：回看最近 L2，发现反复模式 → 升级成 L3 三元组
     > "用户这周三次提'别用 Python' → (用户)-[偏好]->(非Python栈, 置信0.9)"
  2. **图谱更新**：把新事件写进 Graphiti，**自动处理时间覆盖**（旧关系失效）
  3. **去重/合并**：相似事件合并，矛盾的以最新为准
  4. **遗忘**：超过 X 天未召回且未提炼的 L2 降权/归档（模拟艾宾浩斯遗忘曲线）
  5. **Core Memory 修剪**：L1 工作记忆满了，把次要的挤到 L2
- **效果**：你白天对话流畅无卡顿，记忆在"后台默默变聪明"

### 5.6 记忆的可控性（你能看见、能改、能删）

- **记忆查看器**（桌面 app）：列所有 L3 三元组、所有项目档案、时序图谱可视化
- **手动编辑/删除**：你说"这条记错了，删掉"或"忘掉 xxx"，主 agent 执行
- **重要性标注**：你说"这个很重要/不重要"，调检索权重
- **"回想"指令**：你说"llcode 当时为什么用 Letta" → 直接查 L2 决策记录回放

### 5.7 项目档案袋模型

每个项目一个目录 + 索引：
```
~/.llcode/memory/projects/<project-id>/
├── PROFILE.md          # 身份证: 名称/创建时间/技术栈/目标/状态
├── episodic.jsonl      # L2 情景事件
├── semantic.jsonl      # L3 三元组(项目相关)
├── graph/              # Graphiti 子图(这个项目的时序关系)
├── procedures.md       # L4 可复用流程
├── decisions.md        # 关键决策记录(ADR 风格, 含"为什么")
└── artifacts/          # 产出物指针(文件路径,不存内容)
```
全局记忆（跨项目偏好/环境）单独存 `~/.llcode/memory/global/`。

---

## 6. 【新需求】应用启动自动检测本机 agent

### 6.1 检测流程

应用启动时跑一次"环境扫描"，结果存入记忆（L3 全局事实），并显示在桌面 app 顶部的"agent 状态栏"：

```
检测项（按优先级）：
1. PATH 查找：where codex / where claude / where zcode / where agy
2. 版本探测：各跑一次 --version（带超时）
3. 能力探测：
   - codex: 探测能否起 MCP server（codex mcp serve --help）
   - claude: 探测 Agent SDK 可用性
   - agy: 探测 headless 输出捕获是否正常（跑个 echo 测试,因 v2 有坑）
4. 已知安装路径兜底（如 agy 的 IDE 目录）
5. 额外扫描：是否装了其他可调 agent（gemini-cli/aider/...）—— 可扩展
```

### 6.2 检测结果结构

```json
{
  "detected_at": "2026-06-16T18:30:00Z",
  "agents": {
    "codex":      {"path":"C:\\...\\codex.cmd", "version":"0.124.0", "mcp_capable":true,  "status":"ready"},
    "claude":     {"path":"C:\\...\\claude.cmd","version":"2.1.90",  "sdk_capable":true,  "status":"ready"},
    "zcode":      {"path":"...", "version":"?", "mode":"--print", "status":"ready"},
    "antigravity":{"path":"...\\Antigravity IDE\\agy", "version":"?", "headless_ok":"待验证", "status":"warning"}
  }
}
```

### 6.3 检测结果驱动后续行为

- 未检测到的 agent → 不出现在"分工候选"里，主 agent 不会被派给它
- antigravity headless 有坑 → 标记为"受限模式"，主 agent 优先派别的前端替代方案或问你
- 检测结果变化（你新装/卸载 agent）→ 更新记忆 L3，下次自动适应

---

## 7. 【新需求】双模式角色指定 + 并行/串行编排

### 7.1 任务的三种执行形态

```
形态 A: 单任务 → 派一个 agent
形态 B: 复合任务·并行 → 多个 agent 同时干互不依赖的部分
形态 C: 复合任务·串行 → 一个 agent 干完,产出喂给下一个 agent
       例: claude 出方案 → codex 照方案写代码 → zcode 跑测试验证
```

### 7.2 角色指定：双模式

桌面 app 顶部一个模式开关，**每次开新项目时选**（也可随时切）：

**模式 1 · 自动分工（默认，省心）**
- 主 agent 按 §4 能力卡 + 调度员规则自动决定谁干什么
- 你只管说需求，看它在面板里自动派活
- 适合：日常快速任务、你不想操心分工时

**模式 2 · 手动指派（你要掌控时）**
- 主 agent 拆出子任务列表后，**停下来问你**：
  > "这个项目我拆成 4 个子任务，建议这样分工：
  >  ① 架构设计 → claude
  >  ② 后端实现 → codex
  >  ③ UI → antigravity
  >  ④ 测试 → zcode
  >  你要调整吗？（可改 agent / 改顺序 / 改并行串行）"
- 你确认或修改后才执行
- 适合：重要项目、你对分工有明确想法时

**混合**：也可"部分自动部分手动"——你只指定关键子任务的 agent，其余自动。

### 7.3 并行 vs 串行的决策与表达

主 agent 拆解任务时，为每个子任务标注两个属性：

```yaml
subtasks:
  - id: t1
    name: 设计数据库 schema
    agent: claude
    depends_on: []          # 无依赖 → 可与 t2 并行
    mode: parallel
  - id: t2
    name: 设计 UI 原型
    agent: antigravity
    depends_on: []
    mode: parallel
  - id: t3
    name: 实现后端 API
    agent: codex
    depends_on: [t1]        # 等 t1 完成 → 串行
    mode: sequential
  - id: t4
    name: 端到端测试
    agent: zcode
    depends_on: [t3, t2]    # 等 t2/t3 都完成
    mode: sequential
```

**执行引擎**（复用你已有的 `multi-agent-orchestrator` 的 `DependencyGraph` + `ExecutionEngine`）：
- 无依赖的子任务丢进并发池（`maxConcurrency` 可配）
- 有依赖的等前置完成再启动
- 这天然同时支持"纯并行""纯串行""混合 DAG"

### 7.4 子 agent 之间的通讯（串行协作的关键）

你说"把这几个子 agent 通讯起来"——核心是**串行链路里上游产出怎么传给下游**：

- **主 agent 中转**（默认，安全）：上游 agent 产出**结构化摘要**（不是全文），主 agent 把摘要塞进下游 prompt。子 agent 之间不直接连。
- **共享工件区**（效率）：每个项目有个 `workspace/artifacts/` 目录，上游把产出（代码/文档/图）写进去，下游 agent 的工作目录指向这里，直接读文件。比传全文省 token。
- **混合**：小结果走中转摘要，大文件（代码/图）走共享工件区。

**为什么不让他们直接对话**：无人监管的 agent 链容易失控（无限循环、互相误导）。主 agent 中转 = 每一步都有"调度员"看着，符合 §4.3 硬规则 5。

---

## 8. 【新需求】实时查看每个子 agent 在干什么

### 8.1 数据来源：复用现成事件流

| 子 agent | 实时输出来源 |
|---|---|
| codex | MCP server 的 tool 调用流 / `codex exec` stdout |
| claude | **Agent SDK hooks**（before/after tool call, on message）原生流式 |
| zcode | subprocess stdout 流 |
| antigravity | `agy -p` stdout（注意 headless 坑，可能要降级为"只看产出文件"） |

统一抽象成一个 `AgentEventStream`：每个子 agent 跑起来就推事件（`started` / `thinking` / `tool_call` / `output_chunk` / `completed` / `failed`）。

### 8.2 桌面面板设计

```
┌─ 子 Agent 实时面板 ────────────────────────────┐
│ ● codex      [running]  正在: 写 utils/debounce.ts │
│   └ 实时输出(流): export function debounce(...     │
│                  ...滚动中...                       │
│ ● claude     [done]     产出: schema 设计 (2.1KB)  │
│ ● antigravity[running]  正在: 生成登录页原型        │
│ ● zcode      [idle]     等待 t3 完成                │
│                                                    │
│ 主 agent 状态: 正在等 codex 和 antigravity 完成...   │
└────────────────────────────────────────────────────┘
```

- 每个子 agent 一个卡片，状态色标（绿完成/黄运行/灰等待/红失败）
- 点开看实时流式输出（不是跑完才看，是边跑边看）
- 主 agent 的"当前在想什么"也显示（它在等谁、为什么）

### 8.3 飞书侧的轻量呈现

飞书里不方便看长流式输出，所以：
- 实时进度用**精简卡片**推送（谁开始/谁完成，一句话）
- 完整流式输出留在桌面 app 看
- 重要节点（子任务完成、整体完成、需要你决策）才主动发飞书消息打扰你

---

## 9. 飞书对话通道

### 9.1 接入
- 飞书开放平台建"自建应用"，开"机器人"能力
- 收消息：事件订阅 webhook → 桌面 app 起本地 webhook 服务
- 发消息：飞书 API（`im/v1/messages`）发文本/图片/文件
- 扫码连接：OAuth 扫码拿 `user_access_token` 绑定身份

### 9.2 消息流转
```
你飞书发消息 → webhook(桌面app) → 主agent(带项目上下文+记忆召回)
  → 主agent决策(自答/派子agent) → 子agent产出 → 飞书API回推
  → 主agent写记忆(经sleep-time整理)
```

### 9.3 内网穿透
飞书需公网回调 URL。选项：cpolar（国内稳）/ ngrok / 自建 frp（长期最稳）。回调地址 `https://你的域名/webhook/feishu`。

### 9.4 离线降级
飞书不通时，桌面 app 直接对话（同一主 agent、同一记忆库）。飞书只是另一入口。

---

## 10. 实施路线（分阶段，每阶段都能看到东西）

### Phase 0 · 地基验证（0.5 天）
- 装 Letta，起主 agent
- 写 1 个 `run_codex` 工具（优先用 codex as MCP server）
- 终端验证："让 codex 写 hello world" → 跑通 → 记一条 L2 → 能召回
- ✅ 验收：调通 + 记忆写读闭环

### Phase 1 · 自动检测 + 4 个 runner（1-2 天）
- 实现 §6 自动检测（含 agy headless 适配）
- 补 claude(SDK) / zcode / antigravity 的 runner
- 写四张能力卡 + §4.3 调度员守则
- ✅ 验收：复合任务能自动拆解、按能力卡合理派活

### Phase 2 · 并行/串行编排 + 双模式（1-2 天）
- 接入 `DependencyGraph` + `ExecutionEngine`（你已有）
- 实现并行/串行/混合 DAG 执行
- 实现自动分工 + 手动指派双模式
- 实现子 agent 通讯（中转摘要 + 共享工件区）
- ✅ 验收："做个待办 app" 能拆 4 子任务、并行+串行混合跑通

### Phase 3 · 记忆深化（2-3 天，持续打磨）
- 落地 §5 分层结构 + 档案袋目录
- 接 Graphiti 做时序图谱 L2/L3
- 实现 sleep-time compute（后台提炼/遗忘）
- 实现多路召回 + 项目识别
- ✅ 验收：隔一天聊旧项目，能"想起来"

### Phase 4 · 实时面板 + 桌面壳（2-3 天）
- Electron + React，聊天 UI + 子 agent 实时面板（§8）
- 记忆查看器
- ✅ 验收：桌面里完整对话、实时看分工、看记忆

### Phase 5 · 飞书通道（1-2 天）
- 飞书自建应用 + webhook + OAuth 扫码
- 双向消息桥（文本/图片/文件）
- ✅ 验收：飞书发消息 → 主 agent 处理 → 回推

### Phase 6 · 打磨（持续）
- 记忆权重/遗忘曲线调优、图谱可视化
- 子 agent 失败重试、并发限流
- 多项目并行上下文隔离

---

## 11. 待你决策的点

1. **主 agent 大脑**：Letta（推荐，记忆白送）还是直连 LLM API + 自建 §5 记忆层？
2. **飞书**：硬需求（Phase 前移）还是 nice-to-have（按上面顺序，先桌面）？
3. **记忆深度**：要不要上 Graphiti（最强但需 Neo4j/FalkorDB）？还是先用 Letta 内置 Archival（够用、零额外依赖）？—— 建议**先 Letta 内置，Phase 3 验证后再决定升不升级 Graphiti**
4. **agy headless 坑**：是否接受 antigravity 暂时"受限模式"（headless 不稳时降级为只读产出）？

---

## 附 A：与"人脑记忆"对照（设计自查）

| 人脑 | LLCode | 开源来源 |
|---|---|---|
| 工作记忆 | L1 Core Memory | Letta memory block |
| 情景记忆 | L2 Episodic + 时序图谱 | Graphiti |
| 语义记忆 | L3 Archival 三元组 | Letta Archival |
| 程序记忆 | L4 Procedural | procedures.md |
| 睡眠整理 | Sleep-time Compute | Letta sleep-time agent |
| 回忆联想 | 多路召回 | 向量+图谱+时间衰减 |
| 遗忘 | 时间衰减降权 | Ebbinghaus 曲线 |
| 记错/可控 | 记忆查看器 | 可读可改可删 |

## 附 B：关键开源项目清单（已核实）

- **Letta (MemGPT)** — 主 agent + 三层记忆 + sleep-time compute：https://github.com/letta-ai/letta
- **Graphiti (Zep)** — 时序知识图谱记忆，[论文](https://arxiv.org/html/2501.13956v1)证明优于 MemGPT：https://github.com/getzep/graphiti
- **Codex as MCP server** — OpenAI 官方，跨轮长连接：https://developers.openai.com/codex/guides/agents-sdk
- **Claude Agent SDK** — 原生 subagent 并行/串行 + hooks 流式：https://code.claude.com/docs/en/agent-sdk/subagents
- **Mem0** — 独立记忆层（Graphiti 的备选）：https://github.com/mem0ai/mem0
- **Awesome-Agent-Memory** — 记忆机制资料集：https://github.com/TeleAI-UAGI/Awesome-Agent-Memory
