# AgentGuard

面向 Agent Runtime 的可插拔治理与安全执行网关（设计阶段）。核心目标是控制 Agent 的执行权限、生命周期与人工审批，在不牺牲安全约束的前提下减少不必要的审批。

**当前进度**：V1 架构与实验协议提案；运行时代码尚未实现。已有三个离线教学示例。

- [V1 设计入口与实施路线](docs/v1/README.md)
- [系统架构、协议与状态机](docs/v1/architecture.md)
- [接入自己的 Agent Loop](docs/v1/runtime-adapters.md)
- [生命周期 Hooks](docs/v1/hooks.md)
- [审批策略与人的注意力](docs/v1/approval-research.md)
- [评测与验收](docs/v1/evaluation.md)
- [技术调研与原项目学习资料索引](docs/v1/references.md)

## 第一个演示

用户授权 Agent 读取指定订单文件并更新汇总报告：授权范围内的低风险读取可以自动进行；覆盖需要评审具体变更；任务范围外的读取被拒绝且无实际副作用；审批期间文件改变则旧批准失效。服务重启后仍可查询待审批请求，但不能重复执行已领取的写入。

## 历史资料

[原始设计](docs/design.md) · [PR #6 早期模块计划与教学示例](docs/plan/README.md) · [学习资料归档](archive/learning/)

旧计划保留为学习与设计演进记录；与 V1 冲突时以后者为准。沙箱是边界支撑而非本项目主要研究对象。
