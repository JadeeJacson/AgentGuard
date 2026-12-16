# AgentGuard

Agent 工具调用安全网关与沙箱执行系统。网关根据调用者的权限和任务范围决定哪些操作可以执行，沙箱限制获准操作能访问的资源。

**当前进度**　项目设计阶段。[分模块实现计划](docs/plan/README.md) 附带可在本地运行的教学示例。完整网关和沙箱尚未实现。

## 一次文件任务

用户授权 Agent 读取 `input/orders.csv`，把汇总结果写入 `output/summary.md`。在这次任务中，网关按以下规则处理请求。

| Agent 请求 | 网关决策 | 预期行为 |
| --- | --- | --- |
| 读取指定的订单文件 | `allow` | 执行读取，记录结果 |
| 覆盖已有的汇总报告 | `ask` | 展示改动，等待有权限的人批准。等待时保留原文件 |
| 读取任务范围外的文件 | `deny` | 拒绝请求，执行器调用次数为零 |

[设计草案](docs/design.md) 说明谁能审批、批准后如何执行，以及怎样验证工具实际做了什么。

## 从哪里开始

- [项目路线与模块分工](docs/plan/README.md) · [工具接口与接入](docs/plan/01-gateway.md) · [策略候选](docs/plan/02-policy.md)
- [审批与并发](docs/plan/03-approval.md) · [Hooks 实验](docs/plan/04-hooks.md) · [Windows 沙箱入门](docs/plan/05-sandbox.md)
- [执行、审计与恢复](docs/plan/06-runtime.md) · [评测与选型](docs/plan/07-evaluation.md)

[旧学习资料归档](archive/learning/)
