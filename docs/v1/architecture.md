# 系统架构与协议

[返回 V1](README.md)

## 1. 控制面和数据面

```mermaid
flowchart TD
  U[授权主体与审批人] --> C[可信身份入口]
  A[Agent Loop / 第三方 Runtime] --> R[Runtime Adapter]
  R -->|会话与生命周期| G[Governance Core]
  R -->|规范化候选请求| G
  C --> G
  G --> P[Plan / Policy]
  G --> H[Typed Hook Engine]
  G --> Q[Approval Controller]
  P --> D[持久请求与原子领取]
  H --> D
  Q --> D
  D --> W[受管执行器]
  W --> F[受保护资源]
  W --> V[副作用核验与结果释放]
  V --> R
  G --> E[审计事件]
  D --> E
  V --> E
```

治理内核在可信边界处理权限；Runtime Adapter 必须参与控制流（生命周期事件、暂停、恢复），不是被动收集日志。内核不负责模型请求循环、提示词组装算法、记忆策略、模型推理。首版允许进程内接口证明语义，独立部署时客户端仅能经受控 API 访问工作区，工作者与凭证所在服务隔离，客户端不得有直接读写、DB、shell、Docker socket、后台执行路径；不满足则明确只验证了逻辑控制。工具返回和模型都不可信，审批 UI 也必须使用服务端计划而非模型描述。

信任边界包括：身份认证来源、会话/任务授权、配置管理员、工具白名单、代码/进程归属、资源视图、存储事务、审计访问。仅服务端签发 principal 与 task grant；模型不得指定角色或授权范围。V1 威胁模型：恶意/错误模型候选、提示注入、未信任仓库、恶意工具结果、重放、超时、并发更改、崩溃；不声称对宿主管理员失陷、任意本地代码和物理访问安全。禁止不受信任 Hook 代码在可信服务中运行。

## 2. 最小数据合同

以下为逻辑 schema 而非实现；传输 DTO 版本 v1，拒绝未知关键字段，严格类型、大小限制、统一 UTC 与时钟注入。

| 类型 | 必要字段 |
|---|---|
| Principal | principal_id、roles（认证端解析）、tenant_id |
| Grant | task_id、session_id、principal_id、resource_ids、allowed_actions、data_scope、budget、expiry、grant_version、revocation_epoch |
| CallIntent | session_id、run_id、turn_id、tool_call_id、client_request_id、tool_name、arguments、schema_version |
| FrozenPlan | request_id、normalized_args、tool_id/version、resource_id/version、effect_class、data_labels、destination、content_digest、grant_version、policy_version、hook_snapshot_hash、deadline、plan_digest |
| Decision | DENY / ASK / ALLOW、reason_codes、matched_rule_ids、policy_version、risk_features、decision_id |
| Approval | approval_id、request_id、plan_digest、reviewer_id、reviewer_auth_scope、decision、expires_at、reviewed_at、grant/policy/registry/hook versions |
| ExecutionReceipt | request_id、attempt_id、claim_token、status、effect_id、verified_evidence_ref、released_result_ref |
| Checkpoint | session/run/turn、pending request IDs、original tool_call_ids、messages_ref、resume_cursor、adapter_version、checkpoint_version |
| Event | event_id、schema_version、type、request/session/run/turn IDs、parent_event_id、timestamp、actor_ref、versions、state_before/after、reason codes、evidence_ref |

服务端解析资源 ID 与授权路径，不接受任意宿主路径。先对 typed call 执行资源和 schema 校验；受限变换只能产生新候选，重走校验；然后 freeze canonical plan。摘要使用稳定编码（固定键序、明确数字/Unicode 规范；大内容放不可变受控 blob，按摘要引用）。审批绑定实际内容/目标/版本/操作，而不是自然语言请求，也不是只绑定请求 ID。更改必须生成新计划和授权判断。审批不能替代 grant。不能让模型提供计划摘要作为验证凭据。

## 3. 一条请求的控制流

1. 可信服务接收 session admission attempt，校验身份和 grant；准入前不执行项目配置、用户仓库 hook、模型调用；准入后加载可信配置快照，持久 session。
2. Adapter 准备上下文、运行前置生命周期 Hook，来源标注并检查数据释放；调用模型得到候选工具请求（无执行权限）。
3. Gateway 认证、解析、规范化、受限 Hook 变换、重新校验、原子创建冻结计划。幂等键按 principal/session/client_request_id 限定，重复且摘要不同返回冲突。
4. 规则引擎判定硬约束，再依据风险类别选择批准路径； mandatory hook 只能收紧；拒绝、待批不调用执行器。ALLOW 只是候选可领取。
5. ASK 持久化等待状态，Adapter 只保存 pending 与 checkpoint，不伪造工具结果；审批人以独立权限批准原计划，批准在事务中记录。
6. 执行前在服务端重新读取授权/政策/工具及资源版本；版本差异、过期或撤权使请求 STALE / DENIED，不能沿用原批准。匹配的批准才可原子领取一次。
7. Worker 按不可变计划执行有限工具；对可变资源用原子条件写入（事务或 CAS），在实际效果处核对版本；断开连接不能视为取消成功。授权撤销与执行竞争使用执行边界的有序仲裁；已发生效果不可倒推撤销。
8. 核对实际副作用、记录 outcome，再校验数据标签和去向后释放结果；必要后置检查失败可以阻止释放、启动对账，不能把已执行写成“被拒绝”。Adapter 按原 call_id 唯一关联结果后继续。
9. 恢复前重新验证 session、grant、checkpoint 与 pending request。状态未知需对账，不允许自动重做非幂等效果。

## 4. 请求状态机与恢复

```mermaid
stateDiagram-v2
  [*] --> RECEIVED
  RECEIVED --> DENIED
  RECEIVED --> PENDING
  RECEIVED --> READY
  PENDING --> READY: approved
  PENDING --> DENIED
  PENDING --> EXPIRED
  PENDING --> CANCELLED
  PENDING --> STALE
  READY --> STALE
  READY --> CANCELLED
  READY --> CLAIMED: atomic compare & set
  CLAIMED --> EXECUTING
  CLAIMED --> UNKNOWN: crash
  EXECUTING --> SUCCEEDED
  EXECUTING --> FAILED
  EXECUTING --> UNKNOWN
  UNKNOWN --> SUCCEEDED: evidence
  UNKNOWN --> FAILED: evidence
```

非法迁移拒绝；取消、批准与 claim 在同一权威 store 竞争；成功 receipt 不能再次消费。FAILED 仅在有证据说明无未确认效果或已核实失败时使用。UNKNOWN 既不是成功也不是拒绝，阻止非幂等自动重试，保留待对账。执行与日志不一定原子提交；在领取事务写 intent/事件，执行后记录外部证据，恢复检测悬挂领取；本地 fixture 可用操作账本与原子条件提交。外部系统只能依赖幂等键、receipt、对账或人工处理，不宣称 exactly-once 外部副作用。

pending checkpoint 与 request 在参考实现共享 SQLite 事务；跨服务适配无法天然原子，则先持久 request，再持久带 request_id 的 checkpoint，以 deterministic idempotency key 修复 crash window；恢复以 gateway 状态为准。SDK 暂停不等于请求被批准。

## 5. 接口与持久化

先 Python Protocol/dataclass + strict boundary DTO；独立 API 采用 HTTP/JSON、版本化路径、认证由可信本地服务实现。候选 endpoints：POST /v1/sessions/admit；POST /v1/requests（202 pending/ready 或终态）；GET /v1/requests/{id}；POST /v1/requests/{id}/review；POST /v1/requests/{id}/cancel；POST /v1/sessions/{id}/resume；GET /v1/requests/{id}/events（只返回有权限的视图）。请求提交与执行分离，审批人不得直接调用 worker。调用 body 中的 actor 声明不作为认证。API read/review/cancel/query 均独立授权；无权查询不泄露其他请求存在性。

SQLite：grants、sessions/checkpoints、requests/plans、approvals、claims/effects、events/outbox、resource_versions。唯一 idempotency key 和 request claim，短事务、CAS、并发压力测试；不把网络调用塞进持久化事务；event sequence 在事务中提交，可异步导出。日志/追踪不作为授权来源，记录摘要、规则、版本及证据引用，默认不输出秘密/私有正文。用户可见摘要与私有审计分离；撤权后禁止再把旧敏感内容释放进模型。测试时可重放固定事件、版本、时钟与输入，真实效果独立核验。首版不引入 Redis、消息队列、K8s、OPA 服务、分布式追踪系统；先保留清晰 policy 与 enforcement 分离，必要时再替换组件。

## 6. 最小部署与验收

合成文件工作区，固定只读资源、固定计算、受控创建/覆盖；不暴露任意 shell、网络传输或真实凭证。仅逻辑测试阶段可用同进程 fake worker。端到端权限隔离验收需单独服务身份和服务侧资源访问，后续容器只跑固定算例、最小挂载/网络/超时/回收。Docker 是执行支撑不是授权策略也不是强多租户证明。缺少支撑时拒绝后端调用，不自动降级至主机任意执行。
