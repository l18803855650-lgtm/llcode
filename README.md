# LLCode

> 个人主 Agent 调度系统：一个常驻的"主 Agent"，通过飞书（或桌面）和你对话，把你随口说的需求**合理分工**给你电脑上已有的 codex / claude / zcode / antigravity（它们自带的 MCP / skill / plugin 全部复用，不二次开发），并把每个项目的记忆**像人一样长期沉淀**。

详细方案见 [PLAN.md](./PLAN.md)。

## 核心理念

1. **子 agent 零二次开发** — codex/claude/zcode/antigravity 自带能力，主 agent 只派活 + 收结果 + 记账
2. **记忆是灵魂** — 对照人脑五层记忆（工作/情景/语义/程序/遗忘），半年后还能"想起来"
3. **主 agent 越薄越好** — 只是调度员 + 记账员，状态全沉淀在记忆层

## 快速开始

```bash
# 1. 创建虚拟环境
python -m venv .venv
.venv\Scripts\activate

# 2. 安装依赖
pip install -r requirements.txt

# 3. 配置（复制模板，填入你的 API key）
copy config\config.example.yaml config\local.yaml
#   编辑 config\local.yaml 填入 LLM_API_KEY 等

# 4. 跑 Phase 0 验证：对话 -> 调 codex -> 记忆写读
python -m llcode.cli
```

## 项目结构

```
llcode/
├── src/llcode/
│   ├── agents/          # 子 agent runner (codex/claude/zcode/antigravity)
│   ├── memory/          # 五层记忆系统 (核心/情景/语义/程序/睡眠整理)
│   ├── orchestrator/    # 主 agent 调度 (分工决策/并行串行编排)
│   └── cli.py           # 入口
├── config/              # 配置 (local.yaml 不入库)
├── tests/               # 测试
├── data/                # 运行时记忆/状态 (不入库)
└── PLAN.md              # 完整方案
```

## 开发路线

- [x] Phase 0 — 主 agent 调通 codex + 记忆写读闭环
- [ ] Phase 1 — 自动检测 + 4 个 runner + 分工策略
- [ ] Phase 2 — 并行/串行编排 + 双模式
- [ ] Phase 3 — 记忆深化（sleep-time compute + 召回）
- [ ] Phase 4 — 桌面壳 + 实时面板
- [ ] Phase 5 — 飞书通道

## License

MIT
