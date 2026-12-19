# ADR 0016  先补宿主合同，再比较上下文

2026-12-20，选择独立的 guard_runtime.ManagedRuntimeV2，沿用 v0.1.2 网关与检查点表。旧入口仍能执行。
新宿主只注册合成 read/write。使用独立会话，禁止用旧宿主恢复 V2 的 run。profile 固定版本、实验臂与预算。
受信宿主可在待审时追加下一轮用户输入，无法改变已冻结计划。取消会撤下已知的待批请求。
支持协作式停止、整批预算、按完整消息组裁剪、可选重复上限、记录模型用量、审批后重建宿主与重新授权。
普通 C2 是候选默认，未替换旧核心。每个 run 只能有一个活跃驱动者。停止不能抢占网络、已领取操作或卡住的回调。
没有为不同进程并发 resume 提供租约，没有自动重试写入，没有将流式界面、项目插件和 Shell 纳入范围。

参考 [Pi loop](https://github.com/earendil-works/pi/blob/main/packages/agent/src/agent-loop.ts) 的工具前后控制、
取消与用户插入信息，[DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/agent-loop/README.md)
的持久会话、工具注册和取消边界，以及 [TEA 固定版](https://github.com/JadeeJacson/token-efficiency-agent/blob/46aace9a78075c11221ed676e559a445391eb511/agent/loop.py)
的工具消息、轮次与上下文预算。只对这些可测试能力作比较，不宣称完整功能对等。

工具结果逐次调用 Gateway.get。只有本次准许释放且成功时才重放资源标识。写入正文不进入已完成历史，
原生调用参数以明确的占位文本重建。未完批次在可信数据库内仍保留恢复所需参数。原生视图不是逐字复刻。
C0 用上一批 160 题的 524 次已存响应重放，全部请求体指纹、终态和工具观测一致。变体的效果待真实 API 验证。
