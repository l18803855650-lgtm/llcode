# LLCode 前端设计参考

本文档面向后续前端设计和重构。当前实现是独立静态前端，代码位于 `frontend/`，默认通过 HTTP 调用本地 LLCode 后端。

## 定位

LLCode 前端是本地 Agent 调度工作台，不是营销页。第一屏应直接进入可操作界面，让用户看到后端连接、本机智能体、模型接入、执行状态、记忆和飞书桥接。

设计关键词：

- 中文优先，界面文案全部使用简体中文。
- 安静、清晰、工程化，适合长时间打开。
- 信息密度适中，避免大面积装饰和重复卡片。
- 使用状态色表达执行、连接、审批和错误。
- 技术值保持原样，例如模型名、Agent 名、API 地址和密钥占位符。

## 视觉基准

当前视觉方向：

- 左侧深色紧凑导航：`总览`、`任务`、`模型`、`记忆`、`飞书`。
- 主区浅色工作台：顶部标题、操作按钮、状态提示、内容面板。
- 主要强调色：青绿色，用于连接状态、主按钮和运行状态。
- 面板圆角控制在 8px 左右，边框和阴影都要轻。
- 日志、执行 ID、代码内容使用等宽字体。

参考图由 Image Gen 生成，用于风格方向，不作为像素级规范。当前会话生成图保存在 Codex 生成图片目录下；如果需要进项目资产目录，建议另存为 `docs/assets/llcode-frontend-reference.png` 后再引用。

## 当前静态前端

文件结构：

```text
frontend/
  index.html
  css/app.css
  js/api.js
  js/components.js
  js/app.js
  start-frontend.bat
```

启动方式：

```bat
frontend\start-frontend.bat
```

默认访问：

```text
http://127.0.0.1:8088
```

默认后端：

```text
http://127.0.0.1:8765
```

## 后端接入

前端启动时先调用：

```http
GET /api/security
```

如果后端开启访问令牌：

- 普通请求使用 `Authorization: Bearer <token>`。
- SSE 连接不能带自定义 header，因此 token 通过查询参数传递：`?token=<token>`。

如果后端开启 CSRF：

- 写请求带 `X-CSRF-Token`。
- 读请求不用 CSRF。

统一响应结构：

```ts
type ApiEnvelope<T> = {
  ok: boolean
  data: T | null
  error: null | {
    code: string
    message: string
    detail?: unknown
  }
}
```

新前端应始终以 `ok/data/error` 为准，不依赖兼容旧客户端的顶层字段。

## 页面与接口

### 总览

用途：展示后端连接、本机智能体、当前模型、执行状态和最近执行。

接口：

```http
GET /api/status
GET /api/executions?limit=30
GET /api/approval/pending
```

关键展示：

- `detected_agents`：本机智能体列表。
- `active_provider`：当前模型接入。
- `active_project`：当前项目。
- `execution_status`：执行状态。
- `settings`：后端、审批、规划等设置。

### 任务

用途：发送任务、查看执行详情、子任务和日志。

接口：

```http
POST /api/chat
GET /api/executions?limit=30
GET /api/executions/<execution_id>
POST /api/executions/<execution_id>/cancel
GET /api/v1/chat/stream/<client_id>
GET /api/v1/conversations
GET /api/v1/conversations/<conversation_id>/messages
```

发送请求：

```json
{
  "message": "检查后端执行模块并给出优化建议",
  "plan_mode": false,
  "reasoning_effort": "medium",
  "client_id": "browser-tab-uuid"
}
```

设计要求：

- `/api/chat` 返回后立即保存 `execution_id`。
- 优先使用 SSE 展示 `reasoning`、`phase`、`token`、`done`。
- SSE 失败时轮询 `/api/executions/<execution_id>`。
- 取消按钮必须只作用于当前 `execution_id`。
- 不要用单一全局任务状态覆盖多个执行记录。

### 模型

用途：查看、保存、测试和激活模型接入。

接口：

```http
GET /api/providers
POST /api/providers
POST /api/providers/test
POST /api/providers/activate
GET /api/settings
```

表单字段：

- 名称
- 模型
- 接口地址
- 访问密钥
- 上下文窗口
- 保存后设为主模型接入

设计要求：

- 密钥只在输入时填写，不回显完整密钥。
- 测试连接和设为主模型应给出明确成功/失败提示。
- 保存后刷新模型页和总览状态。

### 记忆

用途：查看工作记忆、最近事件、语义事实和流程记忆。

接口：

```http
GET /api/memory
```

展示结构：

- `core`：当前项目、项目说明、用户画像、固定事实。
- `events`：最近事件。
- `facts`：语义事实。
- `procedures`：流程记忆。

### 飞书

用途：配置飞书凭证、启动/停止桥接、生成二维码。

接口：

```http
GET /api/feishu/status
POST /api/feishu/credentials
POST /api/feishu/start
POST /api/feishu/stop
POST /api/feishu/qr
```

设计要求：

- 凭证输入分为应用编号、应用密钥、加密密钥。
- 二维码使用后端返回的 data URL。
- 错误信息显示在飞书页内，不要只写入控制台。

### 审批

用途：全局审批弹层。

接口：

```http
GET /api/approval/pending
POST /api/approval/action
```

操作：

- `allow_once`：允许一次。
- `allow_session`：本会话允许。
- `deny`：拒绝。

## 推荐状态模型

```ts
type FrontendState = {
  view: 'overview' | 'tasks' | 'models' | 'memory' | 'feishu'
  connected: boolean
  security: SecurityDTO | null
  status: RuntimeStatusDTO | null
  providers: ProviderDTO[]
  executions: ExecutionDTO[]
  selectedExecution: ExecutionDTO | null
  memory: MemorySnapshotDTO | null
  feishu: FeishuStatusDTO | null
  approval: ApprovalRequestDTO | null
}
```

关键原则：

- `ExecutionDTO` 按 `execution_id` 管理。
- API client 统一处理 envelope、认证、CSRF 和错误。
- 页面切换后拉取对应数据，不只切换 DOM。
- SSE 只更新执行状态和流式回复，不直接绕过状态层。

## 组件拆分建议

如果后续改为 React/Vue/Svelte，建议按后端能力拆模块：

```text
src/
  api/
    client.ts
    security.ts
    status.ts
    executions.ts
    providers.ts
    memory.ts
    feishu.ts
    approval.ts
  features/
    overview/
    tasks/
    models/
    memory/
    feishu/
    approvals/
  components/
    AppShell
    StatusBadge
    MetricCard
    DataPanel
    EmptyState
    Modal
    LogViewer
  styles/
    tokens.css
```

## 中文文案规范

建议固定翻译：

```text
idle -> 空闲
queued -> 排队中
running -> 执行中
completed -> 已完成
failed -> 失败
cancelled -> 已取消
chat -> 对话
run -> 运行
plan -> 规划
llm -> 大模型
codex -> 本地 Codex
global -> 全局
```

保留原样的技术值：

- provider 名称
- model 名称
- agent 名称
- execution id
- API URL
- token/key 占位符

## 验证清单

前端完成后至少验证：

- `GET /api/security` 可用。
- `GET /api/status`、`GET /api/memory`、`GET /api/providers`、`GET /api/executions` 返回 `ok=true`。
- CORS 预检 `OPTIONS /api/status` 返回允许跨域。
- 未连接后端时能打开连接设置。
- 页面切换会拉取对应数据。
- 空数据状态有中文提示。
- 长 URL、长任务名、长 execution id 不撑破布局。
- 移动端导航不遮挡主要内容。
- 控制台无语法错误和未处理异常。

