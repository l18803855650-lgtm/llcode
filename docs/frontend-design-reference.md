# LLCode 前端设计参考

本文档给新前端使用。当前后端不再内置旧静态页面，前端应作为独立项目运行，通过 HTTP/SSE 调用 LLCode Backend API。

## 产品定位

LLCode 前端不是营销页，而是本地 Agent 调度工作台。第一屏应直接进入可操作的控制台，让用户看到本机 agent、当前 provider、会话、执行状态、审批和记忆概况。

推荐风格：

- 安静、紧凑、工程化，适合长期打开和反复扫描。
- 优先信息密度和状态可读性，少做大面积装饰。
- 用任务状态、日志、审批和配置反馈建立“可控感”。
- 保持浅色/深色主题都可读，但不要依赖单一紫蓝渐变。

## 基础接入

默认后端地址：

```text
http://127.0.0.1:8765
```

服务发现：

```http
GET /
GET /api/security
GET /api/openapi.json
```

统一响应 envelope：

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

注意：为了兼容旧客户端，部分接口会把 `data` 里的常用字段也放在顶层。新前端应以 `ok/data/error` 为准。

## 安全流程

前端启动时先调用：

```http
GET /api/security
```

如果返回 `auth_required=true`：

- 后续请求带 `Authorization: Bearer <token>`。
- token 来源可以是用户输入、本地安全存储或启动参数。

如果返回 `csrf_enabled=true`：

- 写请求带 `X-CSRF-Token: <csrf_token>`。
- 读请求不需要 CSRF。

建议封装一个统一 API client：

- 自动拼接 base URL。
- 自动附加 auth 和 CSRF header。
- 自动 unwrap envelope。
- 对 `ok=false` 统一抛出 typed error。

## 页面结构

### 1. Dashboard

首屏默认页面，调用：

```http
GET /api/status
GET /api/usage
GET /api/executions?limit=10
GET /api/approval/pending
```

展示：

- 当前主 backend、活跃 provider、context window。
- 本机 agent 检测结果。
- 当前项目和记忆摘要。
- 最近执行和当前执行状态。
- 待审批提醒。
- 飞书连接状态。

### 2. Chat Console

核心工作区，调用：

```http
POST /api/chat
GET /api/chat/status
GET /api/executions/<execution_id>
GET /api/v1/chat/stream/<client_id>
```

交互建议：

- 输入框支持普通 chat 和 plan mode 切换。
- 发送后立即保存 `execution_id`。
- 优先用 SSE 展示 reasoning、phase、token、done、error。
- SSE 不可用时轮询 `/api/executions/<execution_id>`。
- 右侧显示 phase、任务 DAG、日志、context tokens。

请求示例：

```json
{
  "message": "检查项目并给出优化建议",
  "plan_mode": false,
  "reasoning_effort": "medium",
  "client_id": "browser-tab-uuid"
}
```

### 3. Executions

执行历史和详情页，调用：

```http
GET /api/executions?limit=50
GET /api/executions/<execution_id>
POST /api/executions/<execution_id>/cancel
```

状态模型：

- `queued`
- `running`
- `completed`
- `failed`
- `cancelled`

详情页应展示：

- 输入任务、mode、backend、run_id。
- phase、reply、error。
- task 列表和每个 task 状态。
- 结构化 logs。
- cancel 按钮只作用于当前 `execution_id`。

### 4. Providers & Settings

模型和编排设置页，调用：

```http
GET /api/providers
POST /api/providers
DELETE /api/providers/<name>
POST /api/providers/test
POST /api/providers/activate
GET /api/settings
POST /api/settings
```

设计建议：

- Provider key 默认只显示 masked。
- 新增/编辑 provider 后提供“测试连接”和“设为主 provider”。
- Settings 使用表单控件：select、number input、toggle。
- 保存后刷新 `/api/status`。

### 5. Agents

Agent 管理可先复用 `/api/status` 的 `detected_agents`，自定义 agent 使用：

```http
POST /api/agents
DELETE /api/agents/<name>
```

建议字段：

- name
- command
- timeout
- found/status/version
- capability/profile

### 6. Memory & Procedures

记忆页调用：

```http
GET /api/memory
```

展示：

- L1 core：当前项目、项目说明、用户画像。
- L2 events：最近事件。
- L3 facts：语义事实。
- L4 procedures：可复用流程。

Procedure 的编辑/运行 API 后续会继续补齐，前端应预留列表、详情、运行记录和学习确认区域。

### 7. Conversations

会话页调用：

```http
GET /api/v1/conversations
POST /api/v1/conversations
GET /api/v1/conversations/<conversation_id>/messages
POST /api/v1/session/switch
```

建议：

- 左侧 conversation list。
- 中间消息详情。
- 右侧恢复上下文摘要。
- 切换会话后刷新 Chat Console。

### 8. Approvals

审批页或全局弹层，调用：

```http
GET /api/approval/pending
POST /api/approval/action
```

行为：

- 轮询或随 execution 状态刷新。
- 显示 agent、task、reason、created_at。
- 支持 `allow_once`、`allow_session`、`deny`。
- 多审批并发时优先使用后端返回的 approval id。

### 9. Feishu

飞书接入页，调用：

```http
GET /api/feishu/status
POST /api/feishu/credentials
POST /api/feishu/qr
POST /api/feishu/start
POST /api/feishu/stop
POST /api/feishu/simulate
```

设计建议：

- 凭证输入分 App ID、App Secret、Encrypt Key。
- QR 结果直接渲染 data URL。
- 状态区显示 enabled、connected、last_error。
- simulate 用于本地测试，不应放在主操作流里。

## 推荐前端状态模型

```ts
type AppState = {
  security: SecurityState
  status: RuntimeStatus | null
  providers: ProviderDTO[]
  activeExecutionId: string | null
  executionsById: Record<string, ExecutionDTO>
  conversations: ConversationDTO[]
  pendingApproval: ApprovalRequestDTO | null
  memorySnapshot: MemorySnapshotDTO | null
}
```

关键原则：

- execution 必须按 `execution_id` 存储，不要只有一个全局状态。
- Chat 页面和 Executions 页面读取同一份 execution store。
- API client 统一处理 envelope、auth、CSRF、错误提示。
- SSE 事件只更新 execution store，不直接操作页面局部状态。

## MVP 页面优先级

1. Dashboard + Chat Console
2. Executions 详情页
3. Providers & Settings
4. Approvals
5. Memory
6. Conversations
7. Feishu
8. Agents 高级配置

## 可视化建议

- 执行状态使用小色点和短标签，不使用大面积警告色。
- DAG task 用紧凑列表或 swimlane，先保证可读。
- 日志使用 monospace、可折叠、可复制。
- Provider/Agent 状态使用表格，支持按 status 过滤。
- Dashboard 使用 2-3 列工作台布局，不做 landing hero。

## 开发校验清单

- 启动前端后先验证 `/api/security`。
- 所有写请求都经过统一 API client。
- 断网、401、403、500、`ok=false` 都有明确错误提示。
- `/api/chat` 返回后立即保存 `execution_id`。
- 刷新页面后可通过 `/api/executions` 恢复最近执行。
- 取消按钮只取消当前 execution。
- 不依赖 Flask 模板、`/static/*` 或旧 `app.js`。
