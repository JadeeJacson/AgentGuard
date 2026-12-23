# AgentGuard

**阶段收尾设计** · [三轮计划与演示](docs/research/closeout/README.md) · [验收与 Dev 配对](docs/research/closeout/study.md) · [后续研究](docs/research/closeout/backlog.md)

**动态 Hook 研究** · [四组方案、离线结果和 API 运行指南](docs/research/task-hooks/README.md)

**v0.2 研究预览** · [任务 Hook 与运行指南](docs/research/v02/README.md) · [版本边界](docs/adr/0019-freeze.md) · [第二批实测与逐题对照](docs/research/live-20261220/README.md)

**2026-12-20** · [ManagedRuntime V2、Hooks 计时与 R5.1](docs/research/next.md) · [R3.1 / R1.1 运行指南](evals/next/README.md) · [个人实验设计](docs/research/solo-study-design.md)

**R1–R5** · [实验报告](docs/research/series.md) · [复现、API 与真人实验](evals/campaign.md) · [ADR](docs/adr/README.md)

扩展实验在 evals/lab。TEA 双宿主、合成许可实验、因子组合和压测已执行。两批模型实验已归档，单人实验仅完成设计。下方保留基础版本说明。

[R1 结果与复现](docs/research/round1.md) · [API 评测指南](evals/reviewer-guide.md) · [ADR 0010](docs/adr/0010-reviewer-boundaries.md)

面向 Agent Runtime 的可插拔治理与安全执行网关（reference foundation）。

**当前进度：** Python 受管 reference loop、确定性策略、类型化 Hooks、持久暂停/审批、限次读预授权和 shadow reviewer、
合成资源执行与审计、HTTP 演示及离线评测已实现。不是生产级 sandbox 或通用安全代理。
[实际实现与限制](docs/implementation-status.md) · [V1 设计](docs/v1/README.md) · [ADR](docs/adr/README.md)

## 快速开始

Python 3.11+，纯离线 demo 不需要模型密钥或第三方依赖。

```bash
python -m agentguard.cli demo
python -m evals.run
python -m evals.scoped
```

完整本地检查（含 FastAPI API 测试）：

```bash
python -m pip install -e ".[service,test]"
python scripts/check.py
```

演示中，读取订单后写报告的请求真正进入 PENDING；重开数据库、以独立 reviewer 身份
批准冻结计划，恢复原 run，报告只有一次写入。实际效果是**合成 SQLite 文档**，
不会访问任意宿主文件、执行命令或发送网络请求。

## 阅读路线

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

### TEA-style research evaluation

See [evals/README.md](evals/README.md), [core review and roadmap](docs/research/core-review-and-roadmap.md) and [ADR 0009](docs/adr/0009-tea-evaluation-infrastructure.md). New paired offline experiments: `python -m evals.experiment run --study hooks` or `--study approval`. Historical Foundation commands remain available.
