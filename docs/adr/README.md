# Architecture Decision Records

以下记录实际基础实现和未完成边界：修改既有决策需新增 ADR 或记录 superseded，
不能把 V1 目标设计误写成已完成。

| ADR | 决策 |
| --- | --- |
| [0001](0001-harness-boundary.md) | 治理内核与自有 Runtime |
| [0002](0002-authority-and-effect.md) | 授权、冻结计划、合成事务效果 |
| [0003](0003-typed-hooks.md) | Hook 能力和可信注册 |
| [0004](0004-approval-and-attention.md) | 持久审批、注意力、shadow |
| [0005](0005-checkpoint-resume.md) | 原 call_id、暂停恢复、幂等 |
| [0006](0006-verify-before-done.md) | 独立检查、CI、可复现证据 |
| [0007](0007-eval-baseline.md) | 固定回放、独立判分与开销探针 |
| [0008](0008-scoped-permit-shadow-reviewer.md) | 限次数预授权、独立 shadow reviewer |
| [0009](0009-tea-evaluation-infrastructure.md) | TEA 式版本、证据、配对与离线审计 |
| [0010](0010-reviewer-boundaries.md) | 执行前复核、许可成本和离线模型建议评测边界 |
| [0011](0011-expanded-contracts.md) | R1 扩展分类题与 Gate 合同组合 |
| [0012](0012-permit-advisor.md) | R2 在线许可建议、成本和额度 |
| [0013](0013-two-hosts.md) | R3 固定 TEA 与受管宿主双轨实验 |
| [0014](0014-factorial.md) | R4 任务配额、因子交互和预检 |
| [0015](0015-human-and-latency.md) | R5 真人研究、并发与延迟 |
| [0016](0016-managed-v2.md) | 受管宿主候选 V2 与基线兼容 |
| [0017](0017-context-and-evidence.md) | R3.1 上下文单因素和 R1.1 可信证据 |
| [0018](0018-permit-contention.md) | R5.1 计划冻结、许可占用与恢复 |
| [0019](0019-freeze.md) | 冻结 v0.1 与 v0.2 预览的版本边界 |
| [0020](0020-task-hooks.md) | 限制型任务 Hook、回执与报告一致性 |
| [0021](0021-evidence.md) | 冲突证据、补证边界和打断估算 |
| [0022](0022-task-hooks-study.md) | 四组任务 Hook、首轮合并与配对判分 |
| [0023](0023-closeout.md) | 受管执行的交付范围、澄清与审批边界、默认策略选择 |
| [0024](0024-closeout-release.md) | 三轮实测归档、交付协议、事务复查与默认策略 |
| [0025](0025-review-binding.md) | 预览绑定审批与独立发布指纹 |
| [0026](0026-closeout-boundaries.md) | Closeout 职责拆分、当前与历史评测边界 |
