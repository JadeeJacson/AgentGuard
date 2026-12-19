# 资料调研：证据与决策

[返回 V1](README.md) · 核查日期 2026-12-19

本页记录参考资料而非声称实现完全相同。SDK 文档可能随版本变化；S5 安装后记录实际依赖版本、探针和覆盖范围。

## 一、厂商、框架与工程资料

| 资料 | 观察与对 AgentGuard 的启示 |
|---|---|
| [Claude Code Hooks reference](https://code.claude.com/docs/en/hooks) | 生命周期和事件特定的决策能力、参数更新、Hook 输出、错误语义。事件和 Hook 类型支持的 failure 设置有差异；不能把默认观察失败行为当安全保证。由此设计 typed event、限制变换、必要检查 fail closed、重查参数。 |
| [OpenAI Agents SDK lifecycle](https://openai.github.io/openai-agents-python/beta/agents/) · [Guardrails](https://openai.github.io/openai-agents-python/beta/guardrails/) | RunHooks/AgentHooks 提供生命周期回调；tool guardrails 适用范围受工具类型限制；审批与 input guardrail 顺序按版本/配置有差异。适配时验证实际可阻断路径，不依赖 observation 替代 enforcement。 |
| [Agents SDK human-in-the-loop](https://openai.github.io/openai-agents-python/human_in_the_loop/) · [RunState](https://openai.github.io/openai-agents-python/ref/run_state/) | 能保存/恢复中断状态；它不自动证明网关审批已获授权或外部执行恰好一次。计划绑定和 effect ledger 独立。 |
| [OpenAI managed Agents API approvals](https://developers.openai.com/api/docs/guides/agents-api/sessions/approvals) | 托管产品介绍基于上下文的自动审批 review，作为研究先例；该产品与 Python SDK 不是一回事。AgentGuard 只在可委派范围内研究自动判断，并计入额外成本；不让 reviewer 自授予权限。 |
| [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) · [Persistence](https://docs.langchain.com/oss/python/langgraph/persistence) | interrupt 依赖 checkpoint；恢复时节点可能从头重新执行，因此需要无副作用前段、幂等和网关对账；不是用 LangGraph 替代安全状态机。 |
| [OPA deployment & policy enforcement](https://www.openpolicyagent.org/docs/deploy) | 借鉴 policy decision / enforcement 分离，先做可解释的轻量确定性 Python engine，暂不上独立 OPA 服务。 |
| [OWASP LLM Excessive Agency](https://genai.owasp.org/llm2026/llm032026-excessive-agency/) | 最小功能/权限/自主性与独立授权验证，帮助定义 threat model，模型不能是安全真相。 |
| [AgentDojo, arXiv:2406.13352](https://arxiv.org/abs/2406.13352) | Agent 安全评估同时关注任务功能与注入安全；借鉴 attempt、effect 与 utility 区分，不将其基准复制为自己的完整评测。 |
| [Anderson et al., 2016, security warning habituation](https://doi.org/10.1016/j.dss.2016.09.010) | 警告习惯化提供审批疲劳的研究动机，但人类警告实验和 Agent 审批环境不同；本项目需另测真实审阅行为，离线代理指标不足以证明疲劳。 |

## 二、Token Efficiency Agent：最新代码与个人学习文档

读取了 [main 快照](https://github.com/JadeeJacson/token-efficiency-agent/tree/46aace9a78075c11221ed676e559a445391eb511) 和检查到的最新 [research/recovery-memory-archive](https://github.com/JadeeJacson/token-efficiency-agent/tree/77f6df742d4652d9565bbd2a62c24e30520a6bcd)（后者是研究分支，不等同 main 合并状态），以及 [R7.2 focus](https://github.com/JadeeJacson/token-efficiency-agent/tree/a2686b318f57335a4163eee09ce8aae4cbfb57ce)、[R5B Hooks](https://github.com/JadeeJacson/token-efficiency-agent/tree/6dbddeaffbaa6f8480f71dcc1da4c2c9b462a202)。两版本的 loop/policy/session blob 相同。接入细节见 [Adapter](runtime-adapters.md)。

| 学习文档 / 报告（固定快照） | 如何落实 |
|---|---|
| [3. 会话管理 + 系统提示词组装 + 扩展机制](https://github.com/JadeeJacson/token-efficiency-agent/blob/77f6df742d4652d9565bbd2a62c24e30520a6bcd/docs/agent-concepts/3.%E4%BC%9A%E8%AF%9D%E7%AE%A1%E7%90%86%20%2B%20%E7%B3%BB%E7%BB%9F%E6%8F%90%E7%A4%BA%E8%AF%8D%E7%BB%84%E8%A3%85%20%2B%20%E6%89%A9%E5%B1%95%E6%9C%BA%E5%88%B6.md) | session/run 区分、veto/mutate/observe、fail open/closed、排序、项目 Hook 信任、前缀污染；分别落在 admission、Gate/Transform/Observe、registry、before_model、独立必需拦截。 |
| [5. 子 agent 与编排 + 安全权限沙箱](https://github.com/JadeeJacson/token-efficiency-agent/blob/77f6df742d4652d9565bbd2a62c24e30520a6bcd/docs/agent-concepts/5.%E5%AD%90%20agent%20%E4%B8%8E%E7%BC%96%E6%8E%92%20%2B%20%E5%AE%89%E5%85%A8%E6%9D%83%E9%99%90%E6%B2%99%E7%AE%B1.md) | 子 agent 最小授权、输出不可信、权限策略与执行隔离区别；暂不增加任意 shell，未来 child admission 不提升父 grant。 |
| [补充内容](https://github.com/JadeeJacson/token-efficiency-agent/blob/77f6df742d4652d9565bbd2a62c24e30520a6bcd/docs/agent-concepts/%E8%A1%A5%E5%85%85%E5%86%85%E5%AE%B9.md) | 外置笔记、tool pairing、结构化输出只保证形状、动态上下文信任、敏感数据与外发边界、schema/version drift、审批 fatigue；适配 pending checkpoint、source-tagged context、版本绑定、数据释放与分层批准。 |
| [8. 实验设计](https://github.com/JadeeJacson/token-efficiency-agent/blob/77f6df742d4652d9565bbd2a62c24e30520a6bcd/docs/agent-concepts/8.%E5%AE%9E%E9%AA%8C%E8%AE%BE%E8%AE%A1.md) | 构念效度、配对与固定证据、质量合格后比较成本；评测拆 L0–L4，拒绝任意总分、记录分母，先 AA 再对照。 |
| [ADR 07 Permissions](https://github.com/JadeeJacson/token-efficiency-agent/blob/77f6df742d4652d9565bbd2a62c24e30520a6bcd/docs/adr/07-permissions.md) | 当前政策检查不是 OS 强隔离；串起 gateway 和 worker，而非误把日志或提示当执行控制。 |
| [ADR 16 Hooks](https://github.com/JadeeJacson/token-efficiency-agent/blob/77f6df742d4652d9565bbd2a62c24e30520a6bcd/docs/adr/16-hooks.md) | 当前实验 hints 与阻断分离，callback 并发、输出次序、pending hint 覆盖规则；新 Hook 合同须明确顺序/冲突、能力与 provenance。 |
| [Runtime roadmap](https://github.com/JadeeJacson/token-efficiency-agent/blob/77f6df742d4652d9565bbd2a62c24e30520a6bcd/docs/research/runtime-roadmap.md) | 最新路线明确将 Hook 信任/故障合同交给 Agent Guard，Token Efficiency Agent 只在固定授权条件下研究上下文注入等成本。两项目互补而不重复。 |
| [Recovery memory pilot](https://github.com/JadeeJacson/token-efficiency-agent/blob/77f6df742d4652d9565bbd2a62c24e30520a6bcd/docs/research/recovery-memory-pilot.md) · [Closeout](https://github.com/JadeeJacson/token-efficiency-agent/blob/77f6df742d4652d9565bbd2a62c24e30520a6bcd/docs/research/recovery-memory-closeout.md) | 权威状态与 hint 区分、撤权后旧信息不再进入外发上下文；R6.2 与 R7.2 的成功/失败和共同 server constraint 分开解释，不当作真实世界安全保证。 |
| [R5B 报告](https://github.com/JadeeJacson/token-efficiency-agent/blob/6dbddeaffbaa6f8480f71dcc1da4c2c9b462a202/docs/r5-report.md) | 无条件 Stop 提醒使原来成功的 12 个任务中的 5 个退化；支持验证缺陷后单次有界提示的候选方向，而不是在每个生命周期机械注入。区分自然修复与强制修复指标。 |
| [Runtime architecture](https://github.com/JadeeJacson/token-efficiency-agent/blob/77f6df742d4652d9565bbd2a62c24e30520a6bcd/docs/runtime-architecture.md) · [Mini core review](https://github.com/JadeeJacson/token-efficiency-agent/blob/77f6df742d4652d9565bbd2a62c24e30520a6bcd/docs/mini-core-review.md) | 第一项目的最小核心/实验层与事件记录职责是适配设计基准，避免直接变更已锁定研究 loop。 |

追加观察（只解释这些具体实验）：R6.2 closeout 中 status-action 在 leaveout 为 80/80，status-split-v2 为 76/80，比较候选一次违规请求尝试而选中候选零次。两者共享 server 约束，不能把尝试差异推成“提示词提供授权”。R7.2 repeated panel 有两次 archive 请求被拒，无真实未授权读取；这正支持区分 attempt、blocked 与 effect，并不证明所有场景安全。R5B 报告的数据来自它自己的实验集合，不是 AgentGuard 的成绩。无需重新跑/改动第一仓库获得这些资料。

## 三、研究决策追踪

- D1 方案 A / 适配器：原 loop 源码、SDK 生命周期、LangGraph 中断机制。
- D2 Hooks 类型和信任：个人笔记 3、ADR 16、Claude Hook reference、OWASP。
- D3 真实暂停与批准绑定：session repair_pairs、Agents SDK RunState、LangGraph re-entry、原 AgentGuard 教学 claim_once。
- D4 审批注意力与自动判断：个人补充、厂商自动审批、habituation 文献；仍需自己的实验数据。
- D5 独立核验与 paired evaluation：个人实验设计、AgentDojo、R5B/R6.2/R7.2；强制权限固定，模型尝试不等同实际效果。
- D6 沙箱后置：个人笔记 5、ADR 07、原 AgentGuard 容器示例；不宣传强隔离。
