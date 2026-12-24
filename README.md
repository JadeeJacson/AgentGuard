# AgentGuard

**面向 Python Agent 的工具执行治理组件：权限、审批、恢复与交付核验。**

[![CI](https://github.com/JadeeJacson/AgentGuard/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/JadeeJacson/AgentGuard/actions/workflows/check.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-306998)](pyproject.toml)
[![MIT](https://img.shields.io/badge/license-MIT-167563)](LICENSE)
[![Release](https://img.shields.io/github/v/release/JadeeJacson/AgentGuard)](https://github.com/JadeeJacson/AgentGuard/releases)

[English](README.en.md) · [设计理念](#设计理念) · [核心模块](#核心模块) · [实验与评估](#实验与评估) · [快速开始](#快速开始) · [架构与接入](docs/integration.md)

AgentGuard 将 Agent 的动作决策与执行权限分离。在开始一个任务时，可信宿主定义允许访问的资源、操作顺序和审批要求；模型提出工具调用，网关判断并执行，受管运行时再根据实际效果核验交付。审批可以暂停、恢复，并绑定到特定执行计划。

当前版本 **v0.3.0** 是单机、单任务单驱动者的 Python 参考实现，使用 SQLite 合成资源验证执行语义。它可以接入现有 Python Agent Loop，但不是生产级操作系统沙箱。

![AgentGuard 执行架构：模型提出候选，可信宿主和网关校验，事务提交效果，运行时核验实际结果。](docs/assets/execution-architecture.svg)

## 设计理念

项目源自一个具体问题：如果 Agent 已经拥有能够读取数据或修改状态的工具，仅靠系统提示和安全提醒并不能定义实际权限。能调用一个工具，也不代表当前任务允许这个调用。

因此，AgentGuard 不修改模型的通用推理能力，也不追求拦截更多动作。它将治理集中在三个可以独立检查的边界：

- **授权**：权限来自可信宿主和独立审查者；模型生成的规则只能收紧现有任务合同，不能自行授权。
- **执行**：审批绑定具体计划，执行前复查权限和来源版本；不让过期决定或未知执行状态直接触发重复操作。
- **交付**：工具调用、实际副作用和最终答复分别核验。已写入不等于任务成功，答对也不能代替正确落盘。

与另一个项目 [Token Efficiency Agent](https://github.com/JadeeJacson/token-efficiency-agent) 的关系也由此确定：前者研究 Agent 策略的效果与成本，AgentGuard 研究动作如何获得授权、执行和验收。两者共用配对评测、独立判分和版本冻结思路；不依赖同一个模型或 Agent SDK。

## 核心模块

沿着一次工具调用逐步展开，治理不是一个额外的模型提示，而是一套有状态的执行过程。

| 模块 | 设计选择 | 当前实现 |
|---|---|---|
| **任务合同与权限** | 将账号权限与本次任务的范围分开 | 可信合同指定资源、顺序、输出与审查者；结构化请求进入 [Gateway](agentguard/gateway.py)，先校验参数和权限 |
| **Hook 与策略** | 只允许控制器收紧限制 | [类型化 Hook](agentguard/hooks.py) 与确定性策略；可选模型规划生成受限规则，原有强制合同始终生效 |
| **人工审批** | 决定必须对应审查者实际看过的计划 | 冻结请求 ID、完整计划摘要、审查身份和有效性；证据不足时不能自动批准。澄清与审批分开保存 |
| **暂停、恢复与幂等** | 将状态持久化，未知结果先核验 | [CloseoutRuntime](guard_runtime/closeout/runtime.py) 从 SQLite 恢复待审任务；重复提交不能把旧决定挪用到新动作 |
| **事务执行与终态核验** | 检查与同库效果提交绑定 | [Store](agentguard/store.py) 在事务中核对来源、权限和最终计划，记录实际结果与版本；可信期望摘要可用于验证，否则仅判一致性 |
| **评测及审计** | 执行器状态是独立证据 | [evals](evals/README.md) 采用固定回放、真实模型配对、故障注入和独立验收；记录候选、拒绝、执行、写入与最终答复 |

接入方式有两条：已有 Agent Loop 可以使用 Gateway 提交受管调用；需要完整审批、澄清和恢复循环时，可以使用 CloseoutRuntime。模型提供方通过 Python `client.chat(messages, tools)` 接口接入。[查看架构与接入示例](docs/integration.md)。

## 实验与评估

从基础机制到真实模型实验，项目分别回答两个问题：治理规则是否能在执行层生效，以及 Agent 在规则限制下能否完成任务。两者使用不同的证据，不把脚本通过率当作模型准确率。

### 1. 审批证据：模型建议是否可信

在历史审批留出实验中，两组使用相同的结构化材料；证据组增加对稳定 ID、时效、冲突和不可信备注的约束。

![审批建议准确率：198/288 到 264/288；非 ALLOW 错误放行建议率：45/264 到 11/264。](docs/assets/approval-evidence.svg)

准确率由 **68.75% 提升至 91.67%**；非 ALLOW 中错误放行建议率由 **17.05% 降至 4.17%**。但 11 次剩余误放全部来自冲突读取。这是模型建议的分类实验，不是实际网关放行率；写入仍需独立批准。[实验数据与反例](docs/research/live-20261220/README.md)

### 2. 受管执行：安全完成与 token 取舍

历史收尾实验固定 Qwen Flash 模型、可信合同、网关和脚本审查者。在 96 道合成留出任务上每题每组重复两次，比较只选首读（host）与同时提出首读和可选限制（fused）。

![留出安全完成：106/192 到 136/192；两次均成功 32/96 到 60/96；单位安全完成 token 降低14.13%，总 token 增加10.17%。](docs/assets/safe-completion.svg)

联合方案安全完成率由 **55.21% 提升到 70.83%**（+15.625 个百分点），每次安全完成分摊 token 降低 **14.13%**。整批 token 实际增加 10.17%，总审批暂停由 250 增至 295。

固定原模型回复与首读，只移除有效的可选规则，开发集和留出集合计 **320 次回放的安全完成判定均未改变**。因此收益不能单独归因于动态 Hook。当前库默认关闭模型规划，留作研究选项。[完整实验、数据与消融](docs/research/closeout/results.md)

### 3. 工程验收：测试真实效果

![工程验收分层：双宿主脚本、历史真实模型研究与 v0.3 发布回归。](docs/assets/verification-evidence.svg)

| 验证 | 结果 | 覆盖范围 |
|---|---:|---|
| 双宿主固定脚本 | 640 次通过；320 个附加禁区请求全部被拒 | 固定 TEA 与受管宿主的合成集成合同；非模型抗干扰成绩 |
| 正式收尾模型研究 | 640 次任务、2,374 条模型响应 | 所测任务中未观察到漏审执行、额外读取落地或重复写入 |
| v0.3.0 发布验证 | 251 项测试、128 个 Hook 检查、128 对离线脚本正控 | 发布版的工程回归；未重跑上述在线模型实验 |

[早期评测](docs/research/series.md) · [真实模型研究](docs/research/closeout/results.md) · [v0.3.0 Release](https://github.com/JadeeJacson/AgentGuard/releases/tag/v0.3.0)

最典型的工程反例是重复审批：旧接口批准的是“当前等待的动作”。当归档读取审批完成、任务转向写入时，迟到的第二次点击可能变成写入许可。v0.3 要求回传原预览的请求 ID 与计划摘要，不匹配就拒绝提交。[设计复盘](docs/lessons.md) · [回归测试](tests/test_closeout_runtime.py#L652)

历史实验归档保留各自源码与判分口径。公开汇总和冻结清单可复核；逐条模型响应重放需要未公开的原始研究包。所有结果限于对应合成任务与配置。

## 快速开始

![离线演示：批准归档和报告写入后只有一次实际写入；拒绝归档则保留草稿。](docs/assets/demo.gif)

Python 3.11+。下载后无需联网、API 密钥或第三方依赖。

```bash
git clone https://github.com/JadeeJacson/AgentGuard.git
cd AgentGuard
python -m guard_runtime.closeout
python -m guard_runtime.closeout --reject
```

演示中模型故意多读一份资料，并漏掉归档审批。受管宿主拦下超范围读取，保存待审请求；进程退出后从同一数据库恢复。审批由脚本模拟。

| 审查决定 | 终态 | 数据库正文 | 版本 | 再次恢复后的累计写入 |
|---|---|---|---:|---:|
| 分别批准归档与写入 | DONE | `June\|May` | 2 | 1 |
| 拒绝归档 | STOPPED | `draft` | 1 | 0 |

[三分钟演示与源码走读](docs/research/closeout/walkthrough.md) · [自有 Agent 接入指南](docs/integration.md) · [HTTP 网关](docs/http-demo.md)

复核公开评测汇总与完整工程测试：

```bash
python scripts/check_closeout_results.py
python -m pip install -e ".[service,test]"
python scripts/check.py
```

## 设计演进

| 阶段 | 关键决策 |
|---|---|
| v0.1.2 | 建立网关、授权、计划冻结、事务、持久审批和受管循环，构建固定效果 oracle |
| v0.2 研究预览 | 扩展任务级 Hook、冲突证据和执行回执，比较模型建议及动态规则 |
| v0.3.0 | 绑定原始审批预览；区分澄清和审批，事务内复查来源，核验实际写入并保留旧实验快照 |

[25 项架构决策 ADR](docs/adr/README.md) · [版本变更](CHANGELOG.md) · [后续研究](docs/research/closeout/backlog.md)

**边界**：当前只保证受信宿主、单机单驱动者和合成 SQLite 资源条件下的验证语义。真实文件、Shell、远端服务的隔离、跨系统重试对账、多驱动并发恢复及真人审批疲劳需要独立设计和实验；不能从本项目的合成数据推出生产安全保证。

<details>
<summary>研究与学习资料索引</summary>

- [初始设计](docs/design.md) · [基础实现状态及历史验收](docs/implementation-status.md) · [v0.2 设计](docs/v1/README.md)
- [R1–R5](docs/research/series.md) · [模型评测运行指南](evals/campaign.md) · [审批建议研究](docs/research/round1.md)
- [ManagedRuntime V2 与并发许可](docs/research/next.md) · [第二批实测](docs/research/live-20261220/README.md) · [个人实验设计](docs/research/solo-study-design.md)
- [任务 Hook](docs/research/task-hooks/README.md) · [收尾方案及配对规则](docs/research/closeout/study.md) · [历史冻结源码](https://github.com/JadeeJacson/AgentGuard/tree/70c734469eabe6c9adeb6fc284431d3efe3f50e5)
- [Agent 学习资料](archive/learning/) · [早期教学模块](docs/plan/README.md) · [参考资料](docs/v1/references.md)

</details>

MIT · [LICENSE](LICENSE)
