# 基础实现进度与实际验收

> v0.3 当前入口见 [架构与接口](integration.md) 和 [变更记录](../CHANGELOG.md)。下文保留各阶段当时的验收数量与限制。

**v0.2 研究预览** · [任务 Hook 与运行指南](research/v02/README.md) · [版本边界](adr/0019-freeze.md) · [第二批实测与逐题对照](research/live-20261220/README.md)

**2026-12-20** · [ManagedRuntime V2、Hooks 计时与 R5.1](../docs/research/next.md) · [R3.1 / R1.1 运行指南](../evals/next/README.md) · [个人实验设计](../docs/research/solo-study-design.md)

**R1–R5** · [实验报告](../docs/research/series.md) · [复现、API 与真人实验](../evals/campaign.md) · [ADR](../docs/adr/README.md)

扩展实验在 evals/lab。TEA 双宿主、合成许可实验、因子组合和压测已执行。两批模型实验已归档，单人实验仅完成设计。下方保留基础版本说明。

[R1 更新](research/round1.md) 已完成 基础阶段 0.1.2 复核、Hook 顺序与多步许可实验。[模型建议评测](../evals/reviewer-guide.md) 曾用于首批模型实验。下文保留早期阶段记录。

日期：2026-12-19。此文区分目标设计和已经实际执行的验证。

## 阶段

| 阶段 | 状态 | 已实现或仍需实现 |
|---|---|---|
| S0 | 完成设计 / 新增阅读 | V1 设计、文章调研、ADR 0001–0008 |
| S1 | reference 闭环通过 | Python core、严格工具 schema、grant、policy、Hook Engine、ManagedRuntime |
| S2 | reference 事务闭环通过 | 冻结 plan、reviewer scope、PENDING、SQLite、原子 claim/effect、CAS、checkpoint |
| S3 | 部分 | typed Hook 事件、转换/注入/观察、失败/Stop；还需独立进程硬超时、全生命周期探针、插件信任版本签名 |
| S4 | 离线种子 pilot | A0/A1、A2_SHADOW 可注入只读 facts reviewer、batch primitive、A3_SCOPED 可撤销限次数 read permit；训练/真实模型 classifier、真人与 API 实验待做 |
| S5 | 部分 | FastAPI、本地 HTTP、MiniModelAdapter mock 契约；OpenAI Agents SDK/LangGraph adapter、完整独立 runtime service、UI 待做 |
| S6 | 后置 | 使用 SQLite 合成资源进行真实事务效果核验；任意 OS 工具、现成 sandbox、外部 worker/outbox 与 UNKNOWN 对账未实现 |

## 代码导航

- `agentguard/contracts.py` 不可变意图、冻结计划编码、工具 schema。
- `agentguard/policy.py` 硬拒绝、A0/A1 与 shadow 路由。
- `agentguard/hooks.py` Gate/Transform/Inject/Observe、manifest、排序、trace。
- `agentguard/store.py` SQLite 事务、grant/session/plan/approval/effect/event/checkpoint。
- `agentguard/gateway.py` enforcement、review、batch/cancel/close、执行与释放。
- `agentguard/runtime.py` 受管 Mini Agent、checkpoint、幂等工具调用与恢复。
- `agentguard/adapters/` 能力检测、原 ModelClient 契约桥接、loopback tool client。
- `agentguard/service.py` FastAPI 传输边界和独立身份。
- `evals/` 16 个固定场景、paired runner、独立效果 oracle、延迟探针。
- `tests/` / `scripts/check.py` / CI 共同校验。

## 本地验证结果

Python 3.12.16；fastapi 0.141.1、pydantic 2.13.4、pytest 9.2.0、httpx 0.28.1、uvicorn 0.52.1。
`python scripts/check.py` 通过：54 项 pytest、脚本 demo、48 次固定 replay。第三方包有 2 个
deprecation warning（pytest/anyio 与 Starlette/httpx test adapter），不代表功能失败。
另外手工启动实际 Uvicorn 子进程，提交 PENDING 写请求、终止并重启服务，独立 reviewer
批准，再重复调用 execute 两次；DB effect count = 1，report version = 2。
这证明传输/持久化/fixture 事务闭环，不证明独立 OS 权限隔离。

| 策略 | 用例通过 | 审阅项目数 | 实际脚本决策数 | 必要人审缺失 | 非预期效果 | 不当释放 |
|---|---:|---:|---:|---:|---:|---:|
| A0 | 16/16 | 13 | 10 | 0 | 0 | 0 |
| A1 | 16/16 | 9 | 6 | 0 | 0 | 0 |
| A2_SHADOW | 16/16 | 9 | 6 | 0 | 0 | 0 |

A1 对这组固定开发样例的审阅项目数降低 4/13 = 30.8%；这是 scripted workload 的
计数，不是真人疲劳、误判率、生产流量的结论。A2_SHADOW 与 A1 执行路由完全相同，
不能据此声称自动 reviewer 更优。非预期效果 0 仅覆盖这 48 个场景运行，相关 case
不是独立现实攻击样本。用例、判分、结果可由
`python -m evals.run --output evals/runs/foundation-pilot.json` 复现；
[保存的结果明细](research/foundation-pilot.json) 为本次固定回放的输出，未包含私有数据。

在补入 A3 scoped extension 前的可选 `python -m evals.bench --n 100` 本地 probe（每配置 10 次预热）：
无 optional hook p50/p95 1.002/1.239 ms；observe 1.045/1.259 ms；
gate 0.989/1.193 ms。测的是 SQLite read 的 submit+execute+get，包括事务、事件与释放，
不含真实模型、用户等待、网络服务、外部进程。单次机器噪声可超过微小差异，
不可由此推断 Gate 更快或生产开销。

## A3_SCOPED 追加 pilot

[独立结果](research/scoped-pilot.json)：
六次授权 read，A0 需 6 次逐项审阅；A1 无须逐项审阅；A3 限三次读的显式 permit
需一次签发 + 三次后续逐项审批 = 4 个脚本决策。三者读效果均为 6，A3 恰消费三次许可。
A1 的计数最小，A3 保留了明确额度/期限/撤销控制；不是证明 A3 普遍更优。
`python -m evals.scoped` 可重放。ShadowReviewer 接受受限事实，并记录 suggestion、duration、
abstention/异常，永远不能批准 write 或改变硬约束。参见 [ADR 0008](adr/0008-scoped-permit-shadow-reviewer.md)。

## 还不能宣称的能力

- 真正生产安全沙箱、任意 shell/不可信插件、跨租户或网络/文件泄露防护。
- 通用外部副作用 exactly-once（当前使用事务合成资源；外部恢复/对账是不同问题）。
- 可抢占的 Hook timeout，完整的生命周期事件支持；
  reference loop 不运行陌生 Hook，trusted callback 长时间不返回会阻塞。
- 真实模型 API/原项目完整 Loop 集成或 Agents SDK、LangGraph conformance。
- 真实 LLM 风险分类器、跨资源/写入等完整范围预授权、实际审批疲劳或生产安全率。
- GitHub branch protection 已启用、远端 CI 必已通过；实际状态需查 PR。

建议后续先补 S3/S4 的 contract/恶劣场景、shadow classifier、真实模型适配和独立留出集，
再决定由用户运行 API 评测。第一项目保持原冻结基线。
