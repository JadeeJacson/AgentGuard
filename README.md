# AgentGuard

[![CI](https://github.com/JadeeJacson/AgentGuard/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/JadeeJacson/AgentGuard/actions/workflows/check.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-306998)](pyproject.toml)
[![MIT](https://img.shields.io/badge/license-MIT-167563)](LICENSE)
[![Release](https://img.shields.io/github/v/release/JadeeJacson/AgentGuard)](https://github.com/JadeeJacson/AgentGuard/releases)

[English](README.en.md) · [设计复盘](docs/lessons.md) · [架构与接入](docs/integration.md) · [实验数据](docs/research/closeout/results.md) · [版本变更](CHANGELOG.md)

**AgentGuard 为 Python Agent 提供可恢复的工具审批和执行核验。**

假设你让 Agent 读两份资料，合成一份报告。它读完第一份，向你申请查看归档。你点了「批准」，页面卡了一下，于是又点了一次。

第二次点击，能批准覆盖报告吗？

在这个项目的早期接口里，能。两次调用都在批准「当前等待的动作」，而第一次调用返回时，Agent 已经走到了下一步。现在，每次审批都要带回你看到的那份计划的请求 ID 和完整摘要。[这个回归测试](tests/test_closeout_runtime.py#L652)会在两次点击之间重建运行器，再检查报告有没有变。

![离线演示图解。重启后分别批准归档和写入，重复恢复仍只写一次。拒绝归档则保留草稿。](docs/assets/demo.gif)

## 跑一遍，再拒绝一次

只需要 Python 3.11+。下载代码后可断网运行，无需模型密钥和第三方依赖。

```bash
git clone https://github.com/JadeeJacson/AgentGuard.git
cd AgentGuard
python -m guard_runtime.closeout
python -m guard_runtime.closeout --reject
```

两次运行从相同的初始数据开始，各用一个临时 SQLite 数据库。脚本模型故意多读一份资料，还漏掉了归档审批。宿主拦下多余的读取，并把归档请求留给模拟审查者。创建请求的进程随后退出。

| 新进程如何处理 | 最终状态 | 数据库里的报告 | 版本 | 再次恢复后的累计写入 |
|---|---|---|---:|---:|
| 分别批准归档和写入 | `DONE` | `June\|May` | 2 | 1 |
| 拒绝读取归档 | `STOPPED` | `draft` | 1 | 0 |

[演示代码](guard_runtime/closeout/demo.py)会从数据库读取正文、版本和实际写入次数。任何一项与预期不符，命令都会失败。

## 谁来判断任务完成了

模型能提出工具调用，也能说「我写好了」。这两句话都需要宿主去核实。

```mermaid
flowchart LR
    M[模型] -->|提出读写| H[宿主检查任务约束]
    H --> G{网关检查权限}
    G -->|需审批| P[保存计划并暂停]
    P -->|原计划获批| T[事务内复查并执行]
    P -->|拒绝| S[停止]
    G -->|允许| T
    T -->|回执| M
    M -->|最终答复| V[核对实际效果和答复]
    T -->|SQLite 记录| V
```

- **限定本次任务。** 即使账号可以读三份资料，宿主也能规定这次只读其中两份，按顺序读。可选的模型规划只能收紧约束，默认关闭。
- **恢复审批。** 澄清问题和批准动作分开保存。重启后，原来的批准只对原计划有效。提交写入前，网关在事务里复查授权和来源版本。
- **核验交付。** 写入成功后，宿主还要核对实际正文、版本、审批记录和最终答复。没有可信参考摘要时，只能确认它们相互一致。

适用范围为单机、每个任务一个驱动者、受信 Python 宿主和 SQLite 合成文档。模型没有数据库直连权限。真实文件、Shell 和远端服务需要各自的隔离及对账机制。

[接入自己的模型](docs/integration.md) · [本地 HTTP 网关](docs/http-demo.md) · [三分钟演示与源码走读](docs/research/closeout/walkthrough.md)

## 一次值得追问的提升

在修订前的单模型实验里，我们让模型在选择第一份资料时，同时提出临时限制。96 道合成留出题，每组每题运行两次，共用相同的强制合同和脚本审查者。

| 历史留出指标 | 只选首读 | 联合规划 |
|---|---:|---:|
| 首读选对 | 117/192 | 182/192 |
| 安全完成 | 106/192（55.21%） | 136/192（70.83%） |
| 两次均安全完成 | 32/96 | 60/96 |
| 总 Token | 843,517 | 929,316 |
| 审批暂停次数 | 250 | 295 |

联合规划多完成 30 次。可当我们固定模型回复和首读，拿掉可选限制，开发集和留出集合计 **320 次回放，没有一次改变安全完成判定**。这批数据支持联合方案在这些题上的表现。临时限制本身贡献了多少，还需要独立实验。

[实验报告与反例](docs/research/closeout/results.md) · [原始研究版本](https://github.com/JadeeJacson/AgentGuard/tree/70c734469eabe6c9adeb6fc284431d3efe3f50e5) · [后续问题](docs/research/closeout/backlog.md)

v0.3 做了工程回归，尚未重测在线模型成绩。以下命令可核对公开汇总和冻结清单。逐条回放需要未公开的原始研究包。

```bash
python scripts/check_closeout_results.py
```

<details>
<summary>开发环境和完整检查</summary>

建议在独立虚拟环境中安装。运行离线评测时使用新的输出目录。

```bash
python -m pip install -e ".[service,test]"
python scripts/check.py
python -m evals.lab.archive verify docs/research/series
python -m evals.hook_grid
python -m evals.closeout_run offline --output evals/runs/local-dev
python -m evals.closeout_run audit --output evals/runs/local-dev
```

</details>

<details>
<summary>历史设计、研究与学习资料</summary>


[历史三轮设计](docs/research/closeout/README.md) · [题集与配对规则](docs/research/closeout/study.md) · [动态 Hook 四组研究](docs/research/task-hooks/README.md) · [旧版 README](https://github.com/JadeeJacson/AgentGuard/blob/1cf084fea41ab90ad0e0200bc9006b88fcd85de4/README.md)

**v0.2 研究预览** · [任务 Hook 与运行指南](docs/research/v02/README.md) · [版本边界](docs/adr/0019-freeze.md) · [第二批实测与逐题对照](docs/research/live-20261220/README.md)

**2026-12-20** · [ManagedRuntime V2、Hooks 计时与 R5.1](docs/research/next.md) · [R3.1 / R1.1 运行指南](evals/next/README.md) · [个人实验设计](docs/research/solo-study-design.md)

**R1–R5** · [实验报告](docs/research/series.md) · [复现、API 与真人实验](evals/campaign.md) · [ADR](docs/adr/README.md)

[R1 结果与复现](docs/research/round1.md) · [API 评测指南](evals/reviewer-guide.md) · [ADR 0010](docs/adr/0010-reviewer-boundaries.md)

- [实现状态、测试和结果](docs/implementation-status.md)
- [本地 HTTP 演示](docs/http-demo.md)
- [架构决策 ADR](docs/adr/README.md)
- [系统架构、协议与状态机](docs/v1/architecture.md)
- [接入自己的 Agent Loop](docs/v1/runtime-adapters.md)
- [生命周期 Hooks](docs/v1/hooks.md)
- [审批策略与人的注意力](docs/v1/approval-research.md)
- [评测与验收](docs/v1/evaluation.md)
- [新文章阅读与设计回应](docs/research/claude-code-best-practices.md)
- [原始参考资料](docs/v1/references.md)

[原始设计](docs/design.md) · [早期模块计划与教学示例](docs/plan/README.md) · [学习资料归档](archive/learning/)

历史计划和教学示例保留。V1 目录是目标设计，实际覆盖以实现状态和测试为准。

[评测架构](evals/README.md) · [核心复审](docs/research/core-review-and-roadmap.md) · [TEA 风格配对基础设施](docs/adr/0009-tea-evaluation-infrastructure.md)

</details>
