# Runtime Adapter：从自己的 Mini Agent 开始

[返回 V1](README.md) · [调研依据](references.md)

## 1. 源码核对（2026-12-19）

固定参考版本：Token Efficiency Agent 最新 main 为 46aace9a78075c11221ed676e559a445391eb511；已检查到研究分支 research/recovery-memory-archive 的最新提交 77f6df742d4652d9565bbd2a62c24e30520a6bcd。两者的 agent/loop.py、agent/session.py、agent/policy.py blob 相同。以下行号针对该快照，日后可能变化。

| 现有位置 | 现有行为 | 接入决策 |
|---|---|---|
| main.py 80–105 | 创建模型、配置和 Agent 后调用 run | 增加独立 admission 入口，放在项目配置/Hook 加载之前；不能只在 run() 里补 start hook |
| agent/loop.py 141–169 | run_id、ResultStore、起止事件、finally 清理 | session 与 run 分离；暂停时保留持久 checkpoint，不把 pending 记录为 run 正常终止 |
| agent/loop.py 170–229 | _build_messages、model.chat、assistant/tool calls | context guard、model invoke/output 事件；未经批准的模型候选不直接派发 |
| agent/loop.py 230–264 | 顺序执行一批工具并写 tool message | 先持久原始 call_id 与请求键；暂停整个批次（V1 串行）；不能重复已有前序结果 |
| agent/loop.py 265–354 | _execute 内 policy、confirm、tool.run | 真正的拦截点；受管 Adapter 必须替换这条执行路径，不能先 tool.run 再上报 |
| agent/loop.py 355 起 | 上下文构建 | Hook 注入按来源和预算约束；不能更改稳定指令的信任级别 |
| agent/loop.py 124 附近 | _display 观察输出，吞掉观察异常 | 只能复用为观察；不将其改名后假装是控制 Hook |
| agent/session.py | repair_pairs 对缺配 tool call 填“结果未知” | 原审计恢复有其目的；受管 pending 绝不能进入这条补齐分支 |
| agent/model.py | 使用 httpx 的 ModelClient（多 provider 边界） | 保留；OpenAI Python SDK 是 API 客户端候选，不是当前基线，不为了它改造历史实验 |
| lab/runtime.py 299、321、416 | 实验 Hook/hints、上下文构建和 _execute 覆盖 | Base 与 Lab 控制路径不同，不能宣称一个 Base Adapter 自动保护所有实验策略；V1 不接原 Lab |

原项目持续研究 token/上下文/恢复等策略；新安全语义不要回写原基线。用 AgentGuard 自己的 managed reference runtime：提取/复用原 loop 的小且稳定的接口思路，记录 pinned SHA、差异、来源及许可，若复制源码前先核对许可和作者授权；默认优先写小型适配与测试 fixture，不整仓复制。

## 2. 最小宿主合同

```python
class RuntimeAdapter(Protocol):
    def capabilities(self) -> CapabilityProfile: ...
    def admit(self, attempt: SessionAttempt) -> AdmissionReceipt: ...
    def begin_run(self, session: SessionRef) -> RunRef: ...
    def before_model(self, context: ContextEnvelope) -> ContextReceipt: ...
    def submit_tool(self, intent: CallIntent) -> RequestReceipt: ...
    def suspend(self, pending: PendingBatch) -> CheckpointRef: ...
    def resume(self, checkpoint: CheckpointRef) -> ResumeReceipt: ...
    def release_tool_result(self, receipt: ExecutionReceipt) -> ReleasedResult: ...
    def end_run(self, outcome: RunOutcome) -> None: ...
```

示意：API 方法不是全部 Hook；宿主回调到治理服务，后者运行 Hook engine、持久化与授权判断。模型客户端无直接访问 protected tools 的注册项；工具名只是网关 proxy，原工具实现仅部署在 worker。reference loop 可保持同步接口与单一工作进程，远端 SDK async 适配另写，不在运行中的 event loop 内嵌 asyncio.run。开头先 fake model 复现，再连接现有 ModelClient。

PendingBatch 保存所有 call_id、已完成结果、下一个 index、pending request id、turn/run、原 assistant tool_calls 和不可变 chat context 引用。收到 ASK 时不阻塞进程或任意轮询模型：先持久化 checkpoint，返回 PAUSED 给 UI/调用端；重新启动后读取同一 pending，取得真实 terminal receipt 才追加 tool message，完成所有配对再请求模型。对 deny/expired/stale 返回类型化非执行结果；unknown 显式未知，写入禁止自动补发。对原会话修复代码只保留兼容读历史或检测缺配；不同 schema 的旧 checkpoint 不无条件加载。

## 3. 能力协商与三条适配路线

| 能力 | 自有受管 Loop | OpenAI Agents SDK | LangGraph adapter |
|---|---|---|---|
| admission prior to session/config | 设计为必需 | SDK 外层入口 | graph 启动/恢复外层入口 |
| model context before send | 必需 | provider 或输入组装层，逐版本探针 | model node 前受管 wrapper |
| forced tool gateway | 必需 | function tool wrapper + 禁用未受管工具 | tool node 只允许 gateway |
| suspend/resume | 持久 pending batch | HITL/RunState 桥接；验证并行调用语义 | interrupt + checkpointer；恢复 node 重入 |
| effect verification & result release | 服务端唯一 | 相同服务端路径 | 相同服务端路径 |
| lifecycle observe | 全事件 | RunHooks/AgentHooks 辅助映射 | nodes/callbacks 辅助映射 |

这是拟验证映射，不是已通过的能力表。CapabilityProfile 必须声明 interceptability、暂停粒度、context release、版本、可观察事件来源。mandatory capability 不存在就拒绝启用相应保护 profile（可明确选择 observational-only，不能提示已受保护）。built-in hosted/server-executed tools、handoff/child/直接外部连接路径默认关闭，除非能证明经过同一授权与结果边界。不要把 SDK tool guardrail 当成全工具通用拦截，检查具体 SDK 版本、工具类型及审批与输入 guardrail 的先后顺序。

OpenAI 三个层次区别：openai Python SDK 仅模型 API 调用；Agents SDK 帮忙执行 loop、hooks、HITL、handoff；OpenAI 托管 agent/session 自动审批服务又是另一产品。自己的 loop 本来存在，不需要第一阶段上 Agents SDK 以重写。第二适配探针固定 SDK 版本，确认 RunHooks 观察事件 vs 实际可停止执行的 wrapper；SDK resume state 不授予执行权限。LangGraph 的 interrupt 恢复会从中断 node 开头重新运行；执行副作用应分节点或由网关幂等状态控制；graph checkpoint 不是 grant。优先比较同一合成 task 在三个 runtime 的冻结决策、pending、effect、release，而不是功能数量。

## 4. 接入验收

- admission 拦截时模型请求计数、项目 Hook 运行计数、工具执行计数都为零。
- 未注册工具或本地原始 tool.run 不可从受管 reference client 到达保护资源。
- 单步/多工具中途 ASK，重启一次、批准一次、恢复多次：前序已完成项不重放，原 call_id 仅有一个语义终态，实际副作用最多一次（本地 fixture）。
- 期间撤权、版本更改、审批人无权、拒绝、过期与未知效果正确传播。
- post-result release 拒绝敏感内容：日志保留最少证据，模型输入中无被拒内容。
- 在所有宣称支持的 adapter 上跑同一 conformance suite（含缺失 capability）；未知/不一致必须标出，而非用 adapter 专属“成功”掩盖差异。
