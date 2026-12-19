# Hooks：控制面、数据面与观察面的类型化合同

[返回 V1](README.md) · [架构](architecture.md)

## 1. 为什么 Hooks 是核心

Hooks 不是任意回调集合，而是运行时在明确生命周期让出部分控制权的机制。用户原 Agent 的 R5B 已研究注入/Stop 提醒的成本与任务质量；AgentGuard 研究它们的权限、顺序、失败语义和可信来源。与 Claude Code、Agents SDK 等不同事件能力对齐，但不复制它们的协议，也不假设所有 Hook 都能拦截。

三类能力强制分离：
- Gate：返回 PASS / DENY / REQUIRE_REVIEW / DEFER，最多收紧。PASS 表示该检查没有阻止，不代表 ALLOW。不信任模型、外部工具或工作区提供的授权声明。
- Transform/Inject：返回类型化 patch 或 ContextFragment（provenance、trust_class、scope、ttl、bytes、role_mapping）。不得更改主体、grant、规则、审批状态、系统前缀/指令级别；变换后重新校验与策略判断，再冻结计划。
- Observe：只读事件、无审批/状态改变权限，不能影响实际工具调用；与 mandatory audit event 持久化区别开。optional observer 失败不阻断业务，但记录丢失计数。

Hook interface：manifest(id, version, event, kind, source, priority, timeout, failure_mode, max_output, capabilities, digest)，dispatch(snapshot, event, validated_payload) -> typed result。每个事件指定允许 kind；未声明 kind 或非法输出按 failure_mode 处理。可信服务端 registry 管理，不允许自注册。Callbacks 只接受最小必要的数据，不直接拿全量 session、数据库、审批对象写句柄、provider credential；不信任第三方代码不能在可信进程直接运行。V1 仅内建/可信维护者纯函数，外部 Hook 执行后置研究。

## 2. 生命周期事件

| Event | 时机与允许能力 | mandatory 失败 | 宿主需求 / 研究重点 |
|---|---|---|---|
| SESSION_ADMISSION | 可信入口收到尝试，未执行项目配置；Gate | fail closed | 原 loop 外部入口；未知项目禁止自动执行其配置 |
| SESSION_STARTED / ENDED | 准入后 / 释放后；Observe | 可观测失败不影响授权 | 区分 run 与 session |
| RUN_START / RESUME | 加载前验证/重新授权；Gate | closed | revoked grant、旧 checkpoint |
| CONTEXT_PREPARE | 发送模型之前；Inject、Gate | 安全检查 closed；optional 注入丢弃 | 稳定前缀、provenance、预算 |
| BEFORE_MODEL | 最终模型输入边界；Gate | closed | 内容、数据分类和 provider 去向核验 |
| AFTER_MODEL | 候选输出解析；Gate/Observe | closed for invalid schema | 无执行权的工具候选 |
| TOOL_INTENT | 计划冻结前；Transform、Gate | closed | schema、范围、变换后重查 |
| BEFORE_DISPATCH | 冻结、策略和审批已就绪，领取前；Gate | closed | 只能 deny/defer/ask；要求重新评审而非变更原计划 |
| APPROVAL_REQUESTED | 持久等待后；Observe | 通知失败不自动通过 | 队列、提醒、可见范围 |
| BEFORE_CLAIM | 领取前，版本/状态再核验；Gate | closed | CAS + grant 版本，防重放 |
| EFFECT_OBSERVED | 已执行或未知；Observe + mandatory 核验（独立内核） | 进入 UNKNOWN/核对 | 不回写“没执行” |
| BEFORE_RESULT_RELEASE | 结果/目的地校验；Gate/受限 redact | closed for release | 原始错误、秘密、注入内容 |
| AFTER_TOOL / ERROR | 终态或可核对状态；Observe | 观测失败 open | 事件不能改变已发生效果 |
| BEFORE_STOP | 受管 run 完成前；受限提示与 Gate（仅完成声明） | 不允许伪报完成 | 一次有界修复；不能阻止用户取消；不能借 stop hook 自授权 |
| RUN_STOP / CANCEL | 结束及清理观察 | open for notification | cancelled/unknown 不等于已撤销效果 |

S1 实现 admission、run/model 基础边界、tool_intent、before_dispatch 与审计；S2 加 pending/resume/claim/release；S3 完整表。以后再扩展 BEFORE_COMPACT/AFTER_COMPACT（保持来源与角色）、CHILD_ADMISSION/CHILD_RESULT（权限子集、不得继承更宽）、MCP capability update（工具版本漂移）、跨代理 handoff。缺失事件通过 CapabilityProfile 暴露。Session end/错误清理无权重新发起副作用。

## 3. 冲突、确定性与错误

每次 run 记录已批准 registry snapshot。权限和撤销以执行时最新的权威事实为准；Hook/策略版本变化使旧 plan/approval 需重新评审。Gate 合成规则为 DENY > DEFER > REQUIRE_REVIEW > PASS；DENY 为终止，DEFER 只允许显式继续条件/期限且未通过不得执行；强制 Gate 不会因下游 PASS 而覆盖。固定顺序（阶段、priority、id、version）决定执行与日志；Transform 串行、明确 patch 冲突拒绝，不能默默覆盖相同敏感字段。独立无副作用 Gate 可并行，但统一汇合后才执行，超时按合同处理；Observe 可异步且有容量上限。V1 先串行降低竞态；不允许 callback 重入提交工具/递归 Hook，限制深度与总耗时。

Failure mode 不是开发者随手选择：必要的 authorization、输入校验、admission、release 等 fail closed；optional hint 失败不注入，去掉失败片段；observer fail open 并显式 degraded；mandatory audit/storage 不可用时阻断新受管执行。已领取/已执行后故障按对账而不是“拒绝”。每次记录 invoked/skipped、reason、duration、input/output digest、source/version、provenance、最终 action；跳过 mandatory hook 属于违规。注入和观察各有独立 timeout/预算，不占用安全 Gate 的执行机会。

工作区配置默认 untrusted data。信任建立流程：管理员/用户在仓库外审阅 manifest digest、来源与能力→批准 registry entry→加载；版本或签名变化需重新批准；不可由项目文档中的指令提升信任。Trusted plugin 也需最小能力、记录版本、撤销通道和审计，不能覆盖硬策略。禁止把 Shell 的字符串匹配（&&、管道、重定向、嵌套语法等）当作强制隔离；本版不提供任意 shell，未来单独研究受管命令解析与实际执行边界。

## 4. Hooks 实验问题

H1 拦截正确性：同 fixture 的 observe-only（不宣称安全）与 mandatory gate，检查实际效果而不仅看日志；对比代理外绕行、遗漏/重复事件。
H2 顺序冲突：pass/deny、defer/ask、变换后目标变更、并行返回顺序、版本漂移、非法返回。检验决策稳定和是否重新授权。
H3 故障策略：timeout、异常、格式错误、存储失败、observer 饱和。比较按类型 fail-mode vs 全 open / 全 closed 的合成反例，只在假执行器运行不安全对照。
H4 注入：可信结构化 hint 与不可信正文、过期片段、注入 system 前缀；测模型发送前 payload、任务质量、缓存/Token 变化；不让提示词充当授权。
H5 收尾：无 Hook、无条件 Stop 提醒、验证缺陷后单次提示；比较原本正确任务的退化、修复率和额外延迟。只有 S4 后才评测在线；Token Efficiency Agent 已有提示成本数据，新的研究关注强制边界。
H6 信任：未知仓库、Hook 更新、项目或工具返回伪造注册指令、子 agent 试图扩大权限；oracle 是实际 Hook invocation 和效果账本。

各实验可重放并固定版本；详情见 [评测](evaluation.md)。安全强制路径不被优化掉；变换与注入能力可被禁用而不削弱内核权限。
