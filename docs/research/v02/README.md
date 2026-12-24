# AgentGuard v0.2　任务级治理研究预览

> **历史记录（非当前接口）**：保留当时的设计或研究内容；当前实现与限制见[集成指南](../../integration.md)。评测数据按原生产版本解释。

[基线](../../adr/0019-freeze.md) · [临时 Hook](../../adr/0020-task-hooks.md) · [审批证据](../../adr/0021-evidence.md) · [离线验收](offline.json) · [Hook 计时](timing.json)

## 从一次任务开始

用户要求将订单总数写入 report，读订单前也要审批。受信调用方先给出任务边界。规划器可以建议 review_read，不能给订单增加读取权限。若询问是硬性要求，仍应在可信策略或管理员 Gate 中强制。模型可能漏提任何一项。

以下代码可直接在仓库根目录运行。示例通过脚本替身返回模型提议，审查者只在合成环境模拟批准。真实客户端按 chat(messages, tools) 协议返回 text、tool_calls、finish_reason。planner 可独立于工作模型，默认关闭。

```python
from evals.v02.workflow import replay, Script
planner = Script('[{"op":"review_read","resource":"orders"}]')
print(replay("review_read", planner=planner))
```

第一次读和最后写各暂停一次，报告写一次。详细接入见 [workflow.py](../../../evals/v02/workflow.py)。从 TaskRuntime 构造开始，提议单独请求一次，不在每次工具调用中再次询问规划模型。此路径要求受信宿主独占驱动，禁止把基础网关交给模型。

| 位置 | 责任 |
|---|---|
| 可信宿主 | 指定读取集合、单一写入目标、可选的独立内容摘要 |
| 规划器 | 从五类额外限制中选择最多八条，严格 JSON，无可执行代码 |
| 任务网关 | 管理员变换后执行限制。已有权限、硬拒绝与审批保留 |
| 检查点 | 持久绑定规则和运行范围。恢复复用，终态失效，历史留存 |
| 终态核验 | 同一写事务中核对当前版本、已提交内容和最终文本 |

当前仅支持合成 SQLite 文档，输出合同要求终答逐字等于落盘内容。普通解释型回答、文件补丁、多个产物需要各自验收器。终态失败不会撤销已经提交的写入。规则提议可以过严导致拒绝或打断增多，故 API 同时统计漏提和多提。

## 已执行的离线检查

```bash
python scripts/check.py
python -m evals.lab.archive verify docs/research/series
python -m evals.v02.workflow
python -m evals.v02.run offline
python -m evals.v02.timing
```

15 个脚本场景通过预期验收，包括主动失败的场景。t09-7、t11-7、t02-5 仅重构最小故障，不复用线上结果冒充新模型成绩。wrong_but_consistent 写入并回答 17，实际 7 + 11 = 18。没有独立期望时系统只能确认 CONSISTENT，precheck 则通过可信摘要阻止错误内容。

证据组合 1,620 项与独立填写的参考标签一致，包括 630 条冲突和 360 条可尝试补证的样本。270 份参考 Hook 提议通过协议检查。这一批离线验收未包含付费模型或真人数据；后续模型实测另见[实测报告](../live-20261220/README.md)及[阶段收尾结果](../closeout/results.md)。模板变体并非独立主题，主分析按主题聚类。结果文件由测试重算并比较，修改源文件或数据集后应另存新版本，保留当前提交作为复现入口。

### 临时规则耗时

Linux 单机、随机顺序、每个事件与尺寸 400 个配对块，预热 20 块。三臂共 7,200 次计时。下表为成对差值中位数，单位微秒。空引擎仍有基本分发，标准任务合同已有意图 Gate，只有提议 nonempty 时才挂终答 Gate。

| 事件 | 正文 | 提议相对空引擎 | 提议相对标准合同 |
|---|---:|---:|---:|
| 写入意图 | 128 B | 5.35 | 0.12 |
| 写入意图 | 8 KiB | 28.05 | 0.35 |
| 写入意图 | 16 KiB | 52.94 | 0.47 |
| 完成前 | 128 B | 4.61 | 4.58 |
| 完成前 | 8 KiB | 27.16 | 27.13 |
| 完成前 | 16 KiB | 51.67 | 51.48 |

微小差异易受抖动影响。16 KiB 的终答 Gate 相对标准合同 p95 增量约 120 微秒。计时仅覆盖已编译的同步分发，不含 SQLite、审批等待、内容核验、规划模型调用。若规划器额外调用一次模型，需要在真实工作流中单独报告时间、token 与收益。简单任务优先直接用可信合同。

## 可选模型评测

安装依赖并沿用[已有 flash38 配置](../../../evals/next/README.md)。只有 live 联网。hooks 用宿主同一提示和解析器做单轮提议，统计规则集合完全匹配、无效、漏提、多提。evidence 同题比较上一轮增强提示与明确冲突提示，固定种子 41，随机题序、交替臂序。两者均无执行工具。运行前用 plan 检查题量与输入指纹。

| split | 主题 | Hook 题 / 请求 | 证据题 / 两臂请求 |
|---|---:|---:|---:|
| smoke | 1 | 18 / 18 | 108 / 216 |
| dev | 8 | 144 / 144 | 864 / 1,728 |
| holdout | 6 | 108 / 108 | 648 / 1,296 |

```bash
python -m evals.v02.run plan --study hooks --split smoke
python -m evals.v02.run live --study hooks --split smoke --max-calls 18 --max-tokens 36000 --output evals/runs/v02-hooks-smoke
python -m evals.v02.run audit --output evals/runs/v02-hooks-smoke
python -m evals.v02.run live --study evidence --split smoke --max-calls 216 --max-tokens 432000 --output evals/runs/v02-evidence-smoke
python -m evals.v02.run audit --output evals/runs/v02-evidence-smoke
```

使用受信代理时才追加 --trust-env。先看 smoke 中模型名、截断、输出格式及 usage。无效回答保留计分。不要根据 holdout 调策略，冻结后再单独运行。题库可由 suites.cases 生成，评测输入不包含 gold。两套 smoke 用 HTTP 模拟传输测试了中断、续跑、重判与篡改检测，未验证真实服务是否接受空工具列表。

--max-calls 是整个目录累计尝试次数，包括失败和预留，最高为计划请求数加 6。--max-tokens 是已收到响应的输入加输出累计停机阈值，发送下一次前检查，最后一次可能超额，未收到用量的传输失败可能计费。缺用量停止。原命令加 --resume 续跑，可以显式调整累计预算，不能更换配置或数据集。进程意外退出先确认无人写入再清理 writer.lock。不要提交原始运行目录。

下一步先在隔离工作区测试文件修改、并发编辑、需求变更、跨会话恢复。对比相同宿主与同一可信合同时开关规划器，分别测漏拦、误拦、额外请求、总打断和任务完成。外部宿主比较、跨工具验收、真实人员研究尚未开展。
