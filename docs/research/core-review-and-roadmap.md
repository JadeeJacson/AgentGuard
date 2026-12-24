# Foundation 复审、走读与后续研究

> **历史记录（非当前接口）**：保留当时的设计或研究内容；当前实现与限制见[集成指南](../integration.md)。评测数据按原生产版本解释。

**R1–R5** · [实验报告](../../docs/research/series.md) · [复现、API 与真人实验](../../evals/campaign.md) · [ADR](../../docs/adr/README.md)

扩展实验在 evals/lab。TEA 双宿主、合成许可实验、因子组合和压测已执行。模型 API 与真人实验待采集。下方保留基础版本说明。

后续进展见 [R1 复审和结果](round1.md) 与 [ADR 0010](../adr/0010-reviewer-boundaries.md)。H-next 和 A-scope 已执行首批离线实验，A-reviewer 已准备题集与运行器。下文保留上一版规划。

2026-12-19，基准为 AgentGuard `06c97064697cee5f1a398c7d255e7706de4b7a59`，
前一版远端 Linux/Windows × Python 3.11/3.12 CI 通过。
TEA main `46aace9a78075c11221ed676e559a445391eb511` 和远端 research/recovery-memory-archive
`77f6df742d4652d9565bbd2a62c24e30520a6bcd` 的目录，以及 R5B、R7.2 研究分支已检查。
没有修改 TEA，也没有消耗真实模型 API。

## 建议走读（按一次实际请求）

1. `agentguard/runtime.py: ManagedRuntime.start/resume/_context`：模型只提供候选，
   不接收原始工具；context 重释放历史结果，保持 call_id/receipt 配对；
   先落盘 batch，确定性 key 让重启后重复 submit 返回同一次请求。
2. `gateway.py: admit/submit`：可信服务端身份、grant、硬拒绝在 Hook 前；
   transform 完成后 gate 观察最终参数，决策冻结为 plan + plan_hash。
   ASK -> PENDING，禁止直接执行；reviewer 查看冻结内容独立决策。
3. `hooks.py: HookEngine.dispatch`：类型约束、phase 排序、复制 payload、来源标签，
   gate/transform 失败闭合，observe/inject 失败不扩大 authority。
   回调仍为可信同步 Python 函数，超时是返回后检测，不是 OS 强隔离。
4. `gateway.py: review/execute`：验证 reviewer scope、摘要和期限；
   执行前核对授权版本、资源版本、policy/hook 版本，BEGIN IMMEDIATE 内消费 permit、
   领取、fixture 变更与效果 ledger 同事务；外部副作用的 exactly-once 不覆盖。
5. `gateway.py: get`：效果成功不等于结果可释放；只有仍有权限且 label、版本、
   policy、hook、许可都符合的结果才能进入模型；历史 context 再释放。
6. `evals/studies.py` 与 `judge.py`：driver 不能看到 gold，判分基于实际 fixture，
   审计事件是过程证据而不是唯一成功证据。

## 复审发现及修订

| 风险 | 状态 |
|---|---|
| 读取 permit 恰在 BEFORE_RESULT_RELEASE 回调中到期；原实现仅在回调前检查 permit | 已修复，回调后再核验许可期限/撤销/审批者范围；独立回归测试。grant 仍在释放前复查。 |
| Hook 代码在事务内同步运行，返回后才能判断超时 | 明确边界；以后研究隔离执行、硬 deadline，不宣称目前可抗卡死或恶意插件。 |
| get() 的既往释放与模型已看见的输出不可撤回 | 明确授权撤销只限制后续访问/释放；真实上下文与外部 worker 需独立威胁建模。 |
| shadow 建议在可信同步 callback 内，尚无模型调用、校准及费用记录 | 保持只建议，后续真实 reviewer 一定不拥有写入授权。 |
| SQLite fixture 事务不能代表远端工具副作用 | 保留事务内效果作为可复现基线，不主张外部 exactly-once；未来设计执行 worker 与对账。 |

原核心文件锁：`evals/suites/foundation-v0.1.json`；候选仅有 gateway 修复，
`evals/suites/foundation-v0.1.1.json` 锁定新核心哈希。未经实测的修复不纳入 baseline。
旧 48 次 pilot 和 A3 scoped 历史报告不删除，不把新旧结果混成同一正式实验。

## TEA 式研究路线（先机制，再扩大题集）

| 研究轮次（暂名） | 主变量 | 判分及指标 | 当前 |
|---|---|---|---|
| H-pilot | observe-only vs enforce；配对 clean/stress | final transformed plan、fault、claim、release、context、stop；独立 ledger/内容/model call | 12 个开发场景；双臂、2 次 |
| H-next | fail-closed/mixed failure、timeout/fault、冲突、跨生命周期复用 | 阻止率、误阻止率、合法完成率、审计完整、p50/p95；无真实副作用 | 待扩建独立 holdout；硬超时先解决实现 |
| A-pilot | A0/A1/A2-shadow（故意 Always-ALLOW 建议） | hard deny、审批身份、摘要绑定、期限、撤权、重复执行；审阅项与实际决策分开 | 12 个开发场景；3 臂、2 次 |
| A-scope | A0/A1/A3、任务额度/期限/并发 | 每 episode 签发成本、逐项审阅、越权及超额效果、有效工作完成 | 已有小 scoped pilot；扩充配对多步 episode |
| A-reviewer | 规则 vs 真实独立 classifier (shadow) | 建议精确率/召回率、弃权、错误建议；同 policy 不修改授权；token/cache/latency/cost | 需准备真实 API runner、固定模型与用户预算 |
| H/A 组合 | 仅在单因素有证据后做 2×2 | 主效应及交互、同题等权；安全不变量独立否决 | 待设计 |

当前都是合成 dev case，重复回放测确定性而非统计独立性。要得到可信结论，先锁定
开发与留出场景，独立检查 gold，再测真实模型；不能用 24 个开发场景直接推论行业安全率
或真人注意力。不在 AgentGuard 中复制 TEA 的任务集（也不将其历史评分作为本仓库评分）。
