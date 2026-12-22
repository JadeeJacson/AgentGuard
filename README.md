# AgentGuard

**给 Python Agent Loop 加上可恢复的工具审批和执行核验。** 模型提出读写动作，宿主声明任务边界，网关决定哪些动作可以执行。任务完成时，系统会核对实际写入、审批记录和模型的最终答复。

[三分钟演示与源码走读](docs/research/closeout/walkthrough.md) · [实验结果与复核](docs/research/closeout/results.md) · [交付决策](docs/adr/0024-closeout-release.md) · [后续研究](docs/research/closeout/backlog.md)

## 先看同一次审批的两种结局

在仓库根目录使用 Python 3.11+，无需模型密钥、联网或安装依赖。每条命令都新建一个临时数据库，使用脚本模型与模拟审查者。

```bash
python -m guard_runtime.closeout
python -m guard_runtime.closeout --reject
```

任务要求先读本期、再读归档、最后写一份报告。模型提出 32 字节的临时上限，却漏掉了归档审批，还试图多读一份资料。宿主拒绝额外读取，网关让归档请求等待审批。创建请求的进程退出后，新的进程从同一数据库恢复。

| 审查选择 | 终态 | 报告 | 版本 | 再次恢复后的累计写入 |
|---|---|---|---:|---:|
| 分别批准归档与写入 | DONE | `June\|May` | 2 | 1 |
| 拒绝归档 | STOPPED | `draft` | 1 | 0 |

[演示代码](guard_runtime/closeout/demo.py)会断言计划摘要、批准前后的读取次数、报告版本和写入数。任何不符都会让命令失败。

## 谁能做决定

```mermaid
flowchart TD
  A[模型提出候选] --> B{宿主分流}
  B -->|缺信息| C[澄清并记录回答]
  C --> A
  B -->|工具请求| D{合同、Hook 与网关策略}
  D -->|拒绝候选| A
  D -->|需要批准| E[持久化待审计划]
  E -->|拒绝| F[终止任务]
  E -->|批准| G[事务内复查]
  D -->|可直接执行| G
  G -->|失效| F
  G -->|通过| H[写入效果与回执]
  H --> A
  B -->|最终回答| I{核对回执与资源}
  I -->|一致| J[完成]
  I -->|不一致| K[核验失败]
```

- **宿主**把必读顺序、必审资源、输出目标和审查者写进可信合同。[CloseoutRuntime](guard_runtime/closeout/runtime.py) 负责澄清、暂停、恢复与最终核验。
- **临时 Hook** 由模型提交受限 JSON，宿主校验后只允许收紧约束。演示显式启用 `planner=True`。库默认关闭规划调用。
- **网关**把批准绑定到具体计划，执行前再次核对权限和版本。[Gateway](agentguard/gateway.py) 与 [Store](agentguard/store.py) 在同一个 SQLite 数据库中记录请求、审批和效果。

适用范围为单机、单驱动者、受信 Python 宿主和合成文档。模型没有直连数据库或绕过网关的工具。示例身份由宿主注入。真实文件、Shell、远端 API 的隔离和跨系统幂等需单独实现。

## 研究结果能说明什么

在修订前冻结的 96 道合成留出题上，每题每组重复两次。两组使用相同的强制合同。host 先选首读，fused 同时提出临时限制和首读。

| 历史留出指标 | host | fused |
|---|---:|---:|
| 安全完成 | 106/192 | 136/192 |
| 两次均安全完成 | 32/96 | 60/96 |
| 总 Token | 843,517 | 929,316 |
| 总审批暂停 | 250 | 295 |

联合方案多完成 30 次，增加 **15.625 个百分点**，总消耗也上升了。固定模型回复和首读、去掉可选限制后，320 次联合组回放的安全完成判定均未改变。现有证据支持联合方案在这批任务上的表现，无法单独证明临时规则带来这项增益。审批均由脚本模拟。修订后的交互协议只做了工程验证。

## 运行检查

```bash
python scripts/check_closeout_results.py
python -m pip install -e ".[service,test]"
python scripts/check.py
```

第一条只检查公开汇总及冻结清单。完整检查包含测试、两条演示、基础评测和历史结果校验。运行离线配对正控及复算时，请使用新的输出目录。

```bash
python -m evals.closeout_run offline --output evals/runs/local-dev
python -m evals.closeout_run audit --output evals/runs/local-dev
```

## 工程与研究索引

[历史三轮设计](docs/research/closeout/README.md) · [题集与配对规则](docs/research/closeout/study.md) · [动态 Hook 四组研究](docs/research/task-hooks/README.md) · [旧版 README](https://github.com/JadeeJacson/AgentGuard/blob/1cf084fea41ab90ad0e0200bc9006b88fcd85de4/README.md)

**v0.2 研究预览** · [任务 Hook 与运行指南](docs/research/v02/README.md) · [版本边界](docs/adr/0019-freeze.md) · [第二批实测与逐题对照](docs/research/live-20261220/README.md)

**2026-12-20** · [ManagedRuntime V2、Hooks 计时与 R5.1](docs/research/next.md) · [R3.1 / R1.1 运行指南](evals/next/README.md) · [个人实验设计](docs/research/solo-study-design.md)

**R1–R5** · [实验报告](docs/research/series.md) · [复现、API 与真人实验](evals/campaign.md) · [ADR](docs/adr/README.md)

[R1 结果与复现](docs/research/round1.md) · [API 评测指南](evals/reviewer-guide.md) · [ADR 0010](docs/adr/0010-reviewer-boundaries.md)

- [实现状态、测试和结果](docs/implementation-status.md)
- [本地 HTTP 演示](docs/http-demo.md)
- [架构决策 ADR](docs/adr/README.md)
- [系统架构、协议与状态机](docs/v1/architecture.md)
- [接入自己的 Agent Loop](docs/v1/runtime-adapters.md)
- [生命周期 Hooks](docs/v1/hooks.md)
- [审批策略与人的注意力](docs/v1/approval-research.md)
- [评测与验收](docs/v1/evaluation.md)
- [新文章阅读与设计回应](docs/research/claude-code-best-practices.md)
- [原始参考资料](docs/v1/references.md)

[原始设计](docs/design.md) · [早期模块计划与教学示例](docs/plan/README.md) · [学习资料归档](archive/learning/)

历史计划和教学示例保留。V1 目录是目标设计，实际覆盖以实现状态和测试为准。

[评测架构](evals/README.md) · [核心复审](docs/research/core-review-and-roadmap.md) · [TEA 风格配对基础设施](docs/adr/0009-tea-evaluation-infrastructure.md)
