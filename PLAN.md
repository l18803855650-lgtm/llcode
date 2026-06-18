# LLCode 后端维护计划

这个计划反映当前代码状态：旧静态前端已经移除，仓库主线聚焦在可被新前端调用的模块化后端。

## 当前边界

- CLI/TUI/飞书/API 共用同一套后端能力。
- Flask 只作为 API 入口，业务逻辑下沉到 `llcode.services`。
- 执行记录由 `ExecutionService` 按 `execution_id` 管理并持久化到 `data/executions`。
- 主 Agent、PlanRunner、DAG 执行通过显式 `ExecutionEventSink` 回传事件，不再依赖 monkey patch。
- 旧内置静态前端已经删除；新前端应独立构建并调用 `/api/*`。

## 已完成

- 服务层模块化：config、provider、agent registry、conversation、memory、execution、approval、Feishu、usage、security、OpenAPI。
- API envelope：统一 `{ok, data, error}`，同时保留必要 legacy 顶层字段。
- 执行中心：支持 execution list/detail/cancel、日志、任务状态、持久化。
- 会话：SQLite/WAL conversation/message CRUD 和 restore。
- Provider：CRUD、激活、连接测试、key masking、reasoning levels。
- Memory：snapshot、recall、procedure DTO。
- Security：可选 Bearer token 与 CSRF。
- Transport：子 agent 执行已抽象为 transport 接口，默认 subprocess。
- 工具安全：内置工具有工作区限制和危险命令拦截。
- 工程清理：移除旧 `ui/static` 与 `ui/templates` 前端资源。

## 下一步优化

1. API schema 强化
   - 为写接口增加显式请求 schema 和错误码枚举。
   - 将 OpenAPI 从轻量手写升级为覆盖 DTO 字段的完整契约。
   - 给前端生成 TypeScript 类型提供稳定输入。

2. 执行中心增强
   - 增加 execution 队列，而不是运行中直接拒绝第二个任务。
   - 将取消信号细化到子任务和 subprocess transport。
   - 增加执行记录清理策略，例如保留最近 N 条或按天归档。

3. 审批隔离
   - 将 `ApprovalPolicy.web_callback` 从 class-level hook 改为实例级 manager。
   - 审批请求绑定 `execution_id`、`conversation_id` 和 agent。
   - 支持多前端客户端并发查看同一审批队列。

4. Memory/Procedure API
   - 补齐 procedure 创建、编辑、删除、运行、学习确认的 REST API。
   - 将私有 memory loader 的使用收口到 `MemoryService`。
   - 增加 reindex 和 recall 参数的 API 契约测试。

5. Agent transport
   - 为 subprocess transport 增加更多单测：stdin、outfile、超时、cwd/env、输出解析。
   - 预留 HTTP/MCP/SDK transport 实现入口。
   - 将 agent capability 与 command template 拆成可验证 DTO。

6. 配置一致性
   - 继续保持 `config.example.yaml` 与 `llcode init` 生成结果一致。
   - 增加配置迁移机制，避免旧 `local.yaml` 缺字段时报错。

7. 前端独立化
   - 按 `docs/frontend-design-reference.md` 新建独立前端工程。
   - 前端只依赖 API envelope、DTO、OpenAPI 和 SSE，不依赖 Flask 模板/static。

## 验证基线

每次改动后至少运行：

```powershell
python -m compileall -q src tests
pytest -q
```

涉及 API 或执行中心时，额外关注：

- `/` 服务发现 JSON。
- `/api/openapi.json` 契约。
- `/api/chat` 返回 `execution_id`。
- `/api/executions/<id>` 可查询执行详情。
- `/api/executions/<id>/cancel` 只取消目标 execution。
- `/api/security` 在启用 token/CSRF 后行为正确。
