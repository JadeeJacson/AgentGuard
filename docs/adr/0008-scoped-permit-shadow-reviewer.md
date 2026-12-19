# ADR 0008 — 限次数读预授权与独立 ShadowReviewer
状态：已实施合成 reference（2026-12-19）；扩展 ADR 0004

## 决策

A3_SCOPED 默认询问合规操作，reviewer 可明确为某 session/grant/资源签发仅限 read 的 permit：
最多 20 次、最长 600 秒，受 grant 过期、版本、policy/hook snapshot 和 reviewer scope
限制。只支持 model-labelled 资源，拒绝未知或越权资源，不能用于 write。
签发本身是一次明确审阅决策，不能在统计中省略。plan 绑定 permit id，在 claim 的 SQLite
事务中重新验证有效期、撤销、reviewer scope、剩余次数并原子消耗。permit 从不覆盖 hard deny
或 Hook ask；额度用尽前并发冻结两个计划时，仅一项可以消耗最后一次，另一项 stale。
撤销不能回滚既有 read；后续结果释放阻断。在 grant 的同一已授权资源上可读取当前版本，
不是对某份历史正文的永久批准。

ShadowReviewer 与决策层分离，接收 RiskFacts（工具、label、内容大小、基线路由/原因、grant version），
不接收完整正文、资源路径、凭证或任意指令。只输出 ALLOW/ASK/DENY/ABSTAIN 和受控原因码/版本；
异常/非法值/耗时超出合同则 ABSTAIN。hard deny 不进入 reviewer。就算 reviewer 建议 ALLOW，
A1 hard policy 与原审批状态不改。当前使用确定性 demo reviewer，支持可信 callback 注入；
未连接任何真实模型，返回后耗时检查不是抢占超时。

## 理由与替代

A1 在确定性低风险场景可能比 A3 更省注意力；A3 提供显式范围和额度控制，而非为了多一个策略
就声称一定更好。所有 permit 签发都需有权限的真实人类角色（当前为合成 reviewer）；
不从旧点击记录推断授权，不允许 scope 自动扩大。批量审阅仍使用每项计划独立 verdict。

## 验收和局限

并发最后一个配额、到期/撤销/role scope 丢失、Hook ASK 不被覆盖、写入不被 permit 放行、
撤销后旧结果、shadow 不越权和异常弃权均有测试。六次固定 read 的 pilot 比较：A0 6 次逐项、
A1 0 次、A3 1 次显式签发+3 次逐项=4。A3 计入签发成本；三者效果数均为 6。
这些仅为脚本式事件数，非真人疲劳或决策时间。未来再做丰富风险事实、校准和受控 LLM reviewer。
