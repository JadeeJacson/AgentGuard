# ADR 0004 — 计划级审批，注意力单独计量
状态：A0/A1 与审批绑定、batch primitive 实施；A2/A3 基础扩展见 ADR 0008，完整研究待做（2026-12-19）

## 背景
[Claude Auto Mode 研究](https://claude.com/resources/articles/auto-mode-default-in-claude-code)
报告受控实验中 1,053 名受试者，注入的一条明显危险提示中人工识别 143 次，
自动分类器阻止 937 次；超过 50 条先前提示时人工识别比例更低。
这是厂商受控研究的特定任务，不是自然发生的违规率或 AgentGuard 自己的成绩。

## 决策
A0 合规操作逐项审；A1 授权内读自动允许，write 必人审。hard deny 不进入审批。
独立 reviewer 的 grant scope 由 server 配置。确认基于原计划 hash，限定期限，不能替代 grant。
重复同 verdict 幂等、不同 verdict 冲突。领取时重核 reviewer scope、expiry 和 plan；
并发状态事务化。批量 API 最多 20 个显式的独立 verdict，每项不改变授权，部分成功可见，
不允许一个自然语言批准覆盖全部。A2_SHADOW 仅记确定性原型建议，不使用真实 LLM，也不改变
A1 执行路线；将来增加模型 reviewer 前先固定 dev/holdout、误放行阈值及成本。
A3 范围型可撤销读计数授权在 [ADR 0008](0008-scoped-permit-shadow-reviewer.md) 后已加入；写入仍必须人审。
审阅呈现次数与审阅项目数、等待与有效审阅时间分别记录；没有真人试验不得宣称降低疲劳。

## 代价
高风险不会由于队列长度自动放行。当前不支持真实用户平台授权/审批委托链。
review_preview 只在可信 reviewer scope 访问，数值与完整内容为合成 fixture；生产需要进一步
资源字段级可见性规则、审计权限与限速。
