# ADR 0003 — 类型化、可信 Hooks 而非任意脚本
状态：部分实施（2026-12-19）

## 决策
Gate 仅收紧；Transform 仅限冻结前 write 的 content 字段（重校验且冲突拒绝）；
Inject 仅 context prepare，标记为 data、单片 2 KiB / 总 8 KiB；Observe 不影响结果。
manifest source 与版本由可信维护者固定（当前以管理员显式版本维护，非代码签名）；先 Transform/Inject，再 Gate，再 Observe，
同类按优先级/id/version 排序并记录 snapshot。Gate 必须检查最终变换后候选；
DENY > DEFER > ASK > PASS。DEFER 当前安全阻止而非持久异步等待。Gate/Transform 异常
fail closed；optional inject/observe 失败仅丢弃输出/记账。admission 在 session insert 前。
BEFORE_MODEL 可信 Gate 能检查最终准备发送的合成上下文，AFTER_MODEL 能检查候选回复；
事件日志只记录安全摘要。Stop gate 未通过返回 FAILED_CHECK，不把工作宣称成功，不自动无界重试。
新增 hook 或版本变化使旧批准 stale。

## 代价
当前只支持可信进程内 callback，超时是返回后的耗时检查，不会中断挂死的 Python 函数；
不支持执行不受信任仓库的代码。source 字符串不构成签名验证，
trusted Python code 与服务进程共享权限。独立进程硬超时、异步观察队列、
重入限制、完整 lifecycle coverage 以后验证。未启用事件不得被解释为保护已生效。
回调不要持有 gateway/DB 句柄或在事务中重入；这不是攻击者隔离机制。

## 验收
冲突/deny 优先、变换重查、非法资源修改拒绝、观察故障隔离、超时、准入拒绝、Stop failed。
