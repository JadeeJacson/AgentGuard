# ADR 0001 — 独立治理内核与自有 Runtime
状态：已实施 reference foundation（2026-12-19）

## 背景
Token Efficiency Agent 已有 provider-neutral httpx ModelClient 和稳定实验基线。
仅代理工具调用无法管会话准入、模型上下文、暂停和恢复；完全改写原 Agent 又会破坏研究基线。
Claude Code 新文 [Rethinking Claude Code best practices](https://claude.dev/blog/rethinking-claude-code-best-practices/)
强调把无法仅靠提示保证的行为交给 harness、权限规则、检查及执行环境。

## 决策
Python 3.11+；先标准库治理核心，Pydantic/FastAPI 只在传输边界。Runtime 与 gateway 协作：
准入→上下文→候选请求→授权→持久等待→执行→结果释放。保留原仓库不动，
参考 loop 自己维护持久 checkpoint，MiniModelAdapter 按固定源码提交
77f6df742d4652d9565bbd2a62c24e30520a6bcd 的 chat(messages, tools) 对接，
不复刻原上下文策略。Adapter 能力不足时不允许宣称全面治理。

## 替代与代价
Go/Rust、Agents SDK、LangGraph 并非没有价值，但起步不增加 runtime/语言复杂性。
未来实测开销、适配需要再迁移。SDK/graph conformance 尚未运行。HTTP 服务目前暴露受管
工具和审批 API，不代表远端完整 runtime 生命周期接入。在进程内调用可信 Principal 是
reference host 的能力，绝不能让不可信代码直接调用核心。模型是候选生成者，不是 authority。

## 验证
test_existing_model_client_contract、test_capabilities、test_resume_after_restart。
mock 客户端验证协议，不代表实际 provider API 或原 Agent loop 已合并集成。
