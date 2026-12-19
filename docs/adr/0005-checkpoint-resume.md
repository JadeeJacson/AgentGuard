# ADR 0005 — 原始 call ID 和幂等请求键的持久暂停
状态：已实施 reference foundation（2026-12-19）

原项目 repair_pairs 恢复历史未配对工具调用不适合真实审批 pending。
受管 loop 在工具派发前保存 batch，按 run/turn/index/call_id 生成确定性幂等键，
保存已有 request receipt；ASK 返回 PAUSED，不补造 tool result。
重启从同一个请求查询/执行，下一步模型发送前重新释放所有结果（不持久化原始 tool result 在
checkpoint），并行 resume 用 checkpoint CAS 检出冲突。
SQLite fixture 的 claim/effect/receipt 原子；若请求执行后 checkpoint 写入前崩溃，
重放同 id 返回旧 receipt 不再执行。真实外部副作用系统不能凭此宣称 exactly once。
历史候选参数、用户 task、最终文本仍在受控 DB 中；真实敏感任务不可接入原型。
跨 provider 消息组装与原 token cache 基线不同；只保留语义工具配对。
