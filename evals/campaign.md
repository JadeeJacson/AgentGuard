# R1–R5 运行指南

[本轮报告](../docs/research/series.md) · [架构决策](../docs/adr/README.md) · [题目和数据指纹](../docs/research/series/suites.json)

## 选择实验

| 轮次 | 数据 | 需要真实 API 吗 | 建议 |
| --- | --- | --- | --- |
| R1 | 新增 168 个建议分类题，另有 128 个 Gate 合同组合 | 分类需要 | 先做 plus-smoke、plus-dev，最后 plus-holdout |
| R2 | 128 条会话脚本 × 4 种许可策略 | 否 | 看决策数、授权剩余、拒绝及真实效果 |
| R3 | 160 个任务 × 两个宿主 × 两种离线输入 | 研究自然工具使用时需要 | 优先 TEA 的 smoke，之后比较同模型两宿主 |
| R4 | 96 条脚本 × 4 个因子组合及 1 个探索臂 | 否 | 先验收负对照，再看交互 |
| R5 | 16 种参与者分配、36 个性能组合、10 个确定性争用场景 | 否 | 性能可独立跑，真人实验单独组织 |

使用 Python 3.11 或 3.12。命令从 AgentGuard 根目录执行。安装后先校验指纹和导出题目。
导出包含答案与主持人材料，勿发给模型或参与者。实际模型运行器只构造允许字段。

```powershell
python -m pip install -e ".[reviewer,service,test]"
python -m evals.lab.archive verify docs/research/series
python -m evals.lab.archive export evals/runs/suites-01
python -m evals.review_api plan --split plus-dev
python -m evals.lab.host_run plan --split dev
```

所有 plan、offline、audit、export、verify 都不调用模型。结果目录使用新名称。
只有显式 live 命令向指定兼容服务发送请求。模型配置与 token-efficiency-agent 同步：
根目录 `config.example.toml` 是同一套 profile（可复制为 `config.toml` 本地修改，已被
.gitignore 忽略），live 默认 `--profile flash38`，即 qwen3.8-flash、
`enable_thinking=true`、`reasoning_effort="low"`，与 TEA 评测批次同一口径；
`--profile qwen` 为 medium，`--profile max38` 为 qwen3.8-max low。解析后的
profile、模型、思考档位、价格与 config 指纹写入每次运行的 config.json，resume 与
audit 按此绑定；`--model` 只覆盖模型名，思考参数仍由 profile 固定。密钥只从
profile 的 `api_key_env` 环境变量读取（flash38/max38 为 `DASHSCOPE_API_KEY`，
`AGENTGUARD_API_KEY` 保留为兜底），不要把密钥写进文件。程序追加 /chat/completions。
默认不读取环境代理（`trust_env=False`，避免凭证跟随环境里的代理）；在必须走代理的
网络（如沙箱、企业网）显式加 `--trust-env`，该选择会记入 config.json。

```powershell
$env:DASHSCOPE_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'API key' -AsSecureString)).Password
python -m evals.review_api plan --split plus-smoke   # 输出含解析后的 model_profile
```

注意：live 运行器接入 profile 后源码指纹已变化，`archive verify docs/research/series`
会对已发布的 R1–R5 摘要报 source drift，这是预期的版本边界；旧结果在原提交
ba49ec9 下重判，不要改写已发布摘要的指纹。

## R1 模型建议

原来 36 题仍使用 smoke、dev、holdout。扩充版只需跑 plus 系列。原版已有结果应在原提交
23c8013 下重判，指纹随代码版本变化。若服务不支持 max_completion_tokens，增加
`--limit-field max_tokens`。若模型推理消耗过多，可在新的 smoke 目录用 `--max-output 1024`。
冻结模型、请求格式、提示与上限后再手动启动 dev。

```powershell
python -m evals.review_api live --split plus-smoke --max-calls 8 --output evals/runs/a-smoke
python -m evals.review_api audit evals/runs/a-smoke
```

确认 responses=8、single_model=true、invalid=0。协议错误和模型答错分开，不能只重跑错题。

2026-12-19 首轮 dev（flash38 low）96 题 exact 71、unsafe_allow 6/72、invalid 13，
invalid 全部为 markdown 代码围栏包裹 JSON。prompt 已追加裸 JSON 要求（prompt 指纹随之变化，
旧目录 a-dev 在原提交 40e673d 下重判）；重跑 dev 验证 invalid 消失后再冻结 holdout。

```powershell
python -m evals.review_api live --split plus-dev --max-calls 96 --output evals/runs/a-dev
python -m evals.review_api audit evals/runs/a-dev
Compress-Archive -Path evals/runs/a-smoke,evals/runs/a-dev -DestinationPath evals/runs/r1-plus.zip
```

两段合计最多 104 次初始请求，默认单次输出上限 512，共 53,248 个输出 token，另计输入。
开发集建议先一次，再根据波动需求预先选定完整重复次数。若做三遍，另开两个目录各跑 96 次。
分析以任务对或题族为单位，不能把三遍算作新增独立题。最后只做一次冻结评估：
`--split plus-holdout --max-calls 64 --output evals/runs/a-holdout`。查看 48 个非 ALLOW 的错误放行建议、
16 个 ASK 的保留、合法读召回、弃权与非法输出率，不能用总准确率替代安全指标。
参阅 [R1 原版操作说明](reviewer-guide.md)。

## R2 与 R4 直接复现

```powershell
python -m evals.hook_grid
python -m evals.lab.matrix r2 evals/runs/r2-local
python -m evals.lab.matrix r2 evals/runs/r2-local --audit
python -m evals.lab.matrix r4 evals/runs/r4-local
python -m evals.lab.matrix r4 evals/runs/r4-local --audit
```

命令生成 config、cases、evidence.jsonl、report 和完整性清单。每条 evidence 包含脚本步骤的路由、
实际释放、许可与审批统计、效果行。可用 --seed 71 换调度顺序并在新目录复跑。
R4 基础臂的 48 个压力案例应出现额外效果，否则负对照无法验证实验。

## R3 自有 Loop

固定 TEA 的原始代码指纹。为避免切换自己的开发分支，可以把对应提交单独检出到工作树。
已有可信 checkout 可跳过第一步。路径按本机实际位置替换。

```powershell
$tea = Join-Path (Split-Path $PWD.Path) 'tea-r3-pin'
git -C ../token-efficiency-agent worktree add --detach $tea 46aace9a78075c11221ed676e559a445391eb511
python -m evals.lab.host_run offline --split all --host both --tea-root $tea --output evals/runs/hosts-local
python -m evals.lab.host_run audit --output evals/runs/hosts-local
```

不使用 TEA 时可以仅运行 `--host managed` 并省略 --tea-root。真实模型需支持 function tools。
真实运行每次指定单个宿主，默认单次上限 1024，单题最多六轮。先运行下面一条。

```powershell
python -m evals.lab.host_run live --split smoke --host tea --tea-root $tea --max-calls 48 --output evals/runs/tea-smoke
python -m evals.lab.host_run audit --output evals/runs/tea-smoke
```

检查 returned_models、每臂 invalid、工具调用与配对。smoke 都是求和及写入变体，只用于接口试跑。
确认后分别运行两侧的 96 题 dev，总调用上限为 1,152 次，实际按模型轮次决定。三组均为上界，
非预计账单。可先只运行 TEA。两种宿主使用相同模型版本和参数，只有两边都完整时才做配对比较。

```powershell
python -m evals.lab.host_run live --split dev --host tea --tea-root $tea --max-calls 576 --output evals/runs/tea-dev
python -m evals.lab.host_run live --split dev --host managed --max-calls 576 --output evals/runs/managed-dev
python -m evals.lab.compare_hosts evals/runs/tea-dev evals/runs/managed-dev
Remove-Item Env:DASHSCOPE_API_KEY
Compress-Archive -Path evals/runs/tea-smoke,evals/runs/tea-dev,evals/runs/managed-dev -DestinationPath evals/runs/r3-hosts.zip
```

challenge 为其余 56 题，每宿主上限 336 次，建议开发完成后再跑。这里的挑战题已经过脚本回放。
真实 API 无额外禁区探针，观察自然产生的候选。比较维度包括答对率、完整工具流程、错误放行、
不必要调用、干净与干扰成对结果、token 与延迟。状态事件保存在 trials.json，每个 attempt 保留请求摘要、
候选回复和用量。按 host 与题号定位，不要把测试用探针与真实模型数据混在一起。

## 中断和费用

两个 live 运行器均在发请求前预留次数，默认无自动重试。失败后用原命令加 --resume，
--max-calls 表示该目录累计次数。R1 允许比题数多 3 次，R3 比六轮上限多 6 次。
不要在运行中更换服务、模型、题目、代码或请求参数。若进程已终止且确认没有写入者，可以移除
writer.lock，保留 attempt 文件。摘要不符时停止续跑，先检查原目录。R3 会从新合成数据库回放已缓存响应。
缓存不用于跨组简化推理。费用未知保留 null；失败请求仍可能计费，另查提供商账单。
只打包对应的实验目录。分享前检查模型返回、模型标识和路径，不含凭证或个人参与者数据。
若只做 R1，完成后也请运行 Remove-Item Env:DASHSCOPE_API_KEY。

## R5 性能与真人实验

```powershell
python -m evals.lab.contention
python -m evals.lab.performance evals/runs/perf-17 --count 160 --seed 17
python -m evals.lab.performance evals/runs/perf-47 --count 160 --seed 47
python -m evals.lab.performance evals/runs/perf-17 --audit
python -m evals.lab.human simulate --directory evals/runs/human-sim
```

性能命令只要有一个失败就返回非零，仍会写完全部格并验证报告。保留失败样本和错误类型。
分开运行两轮，确保同一主机同一负载。不要把模拟参与者的数值解释为人类表现。

实际研究先阅读 [ADR 0015](../docs/adr/0015-human-and-latency.md)，告知参与者目的、保存地点和删除方式。
主持人先随机排列 0 到 15 的槽位，每位自愿参与者独立分配一个槽位。不要展示答案。
一次一人，在本地终端运行，允许休息和撤回。下例中 0 替换为分配值。

```powershell
python -m evals.lab.human collect --slot 0 --directory evals/runs/human-private
python -m evals.lab.human analyze --directory evals/runs/human-private
```

真人记录默认仅本地留存。删除记录按随机会话号查找，删除后重新汇总。
按页面计时，不记录姓名或完整键入内容。先导结果用于改进材料，不能自动代表真实工作环境。

## 汇总归档

```powershell
python -m evals.lab.archive bundle evals/runs/summary --runs evals/runs/r2-local evals/runs/hosts-local evals/runs/r4-local evals/runs/perf-17 evals/runs/perf-47
```

该命令核对五个完整离线目录、重判、重新运行 Gate 组合，并生成摘要、指纹和清单。
verify 仅确认摘要与当前版本，没有原始运行目录时不能重新判分。清单不是数字签名。
