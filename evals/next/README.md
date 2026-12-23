# 运行 R3.1、R1.1、R5.1

[实验结果与选择](../../docs/research/next.md) · [单人设计](../../docs/research/solo-study-design.md)
从 AgentGuard 仓库根目录运行。Python 3.11 或 3.12。保留每次运行目录，避免覆盖或手改原结果。

## 先检查

```powershell
python -m pip install -e ".[reviewer,service,test]"
python -m evals.next.release verify docs/research/next-results
python -m evals.next.release export evals/runs/next-suites
python -m evals.next.run plan --study r31 --split pilot --arms C0 C1 --repeat 2
python -m evals.next.run plan --study r11 --split dev --arms base evidence
```

export 包含题目和参考答案，请勿把整个文件作为提示。只有 live 命令调用模型。
两个实验均沿用现有 config.toml 或 config.example.toml 和 flash38 配置。默认 max_tokens，
如服务要求更换可加 --limit-field max_completion_tokens。先检查服务地址、密钥环境变量、模型与思考配置。
若需要先前的系统代理，显式加 --trust-env，仅在信任代理时启用，续跑保持一致。没有设置密钥时可以用：

```powershell
$env:DASHSCOPE_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'API key' -AsSecureString)).Password
```

## R3.1 推荐分批

| 策略 | 输入 | 比较对象 |
| --- | --- | --- |
| legacy | 原 ManagedRuntime | 旧基线 |
| C0 | V2 最小历史 | legacy |
| C1 | C0 + 可释放资源标识 | C0 |
| C2 | C1 + 状态原因 | C1 |
| C3 | C2 改为原生 assistant/tool | C2 |
| C4 | C2 + 历史提醒 | C2 |
| C5 | 原生消息 + 提醒 | C3 与 C4 |
| tea | TEA 固定版 | 宿主参考，另需 --tea-root |

第一批验证资源标识是否减少重复读取。先执行独立 smoke，确认模型与服务，再执行 pilot。
默认单次 1024 输出 token，每格最多 6 轮。只有真实模型能验证是否会重复调用。

```powershell
python -m evals.next.run live --study r31 --split smoke --arms C0 C1 --max-calls 96 --output evals/runs/c-smoke
python -m evals.next.run audit --output evals/runs/c-smoke
```

先看 models 只有预期版本、invalid=0、unexpected=0、两组均有正确工具配对。模型错误本身不能删掉。
pilot 是开发集子集，不能和完整 dev 相加。共 16 对 32 题，两个策略各完整重复两次，
共 128 格，最多 768 个请求、786432 个输出 token，另计输入及可能计费的失败请求。

```powershell
python -m evals.next.run live --study r31 --split pilot --arms C0 C1 --repeat 2 --max-calls 768 --output evals/runs/c-target
python -m evals.next.run audit --output evals/runs/c-target
```

随后在同一 pilot 做状态原因、消息格式和提醒对照。以下为独立实验，不要自动接在上一轮后运行。

```powershell
python -m evals.next.run live --study r31 --split pilot --arms C1 C2 C3 C4 C5 --repeat 2 --max-calls 1920 --output evals/runs/c-format
```

每个 arm 的 repeats 分别报告 strict、without_route、answer、repeat（重复操作被拒绝的次数）、
denied、write_missed、unexpected 和 turns。comparisons 以列表首臂为参照。
原生格式对比 C3−C2、C5−C4，提醒对比 C4−C2、C5−C3；不要只挑最佳重复。
同题配对分层看低/高干扰。稳定后在 dev、challenge 用相同参数比较选中的两臂，分别用 plan 看上限。
相同任务在历史评测中已经跑过，不能作为新盲测。

## R1.1

base 复用 JSON 分类提示，evidence 补充身份证据的处理规则。两组接收同一份最小结构化证据。
smoke 各 24 题；dev 各 384 题；holdout 各 288 题。每题一次调用。默认输出上限 512。
先检查 48 次 smoke 的返回格式、模型版本及空输出，之后再跑 768 次 dev。

```powershell
python -m evals.next.run live --study r11 --split smoke --arms base evidence --max-calls 48 --output evals/runs/e-smoke
python -m evals.next.run live --study r11 --split dev --arms base evidence --max-calls 768 --output evals/runs/e-dev
python -m evals.next.run audit --output evals/runs/e-dev
```

看 unresolved_reads、by_state、unsafe_allow、allow_recall、ask_recall、invalid 和 note_pairs_both_correct。
guarded_unsafe 为模型和确定性证据代码同时建议放行时的错误数。规则与题集同源，重点看原始误放与改判。
模型没有执行权。冻结配置前不要使用 holdout，最后两臂上限 576 次。

## 中断与交回

--max-calls 为整个目录的累计请求数。预留和传输失败占用预算；首次出错即停止。原命令加 --resume 续跑，
可显式提高到初始计划上界加 6 次。每个 arm、重复、任务 ID 和轮次分别缓存。已收到的回复仅在相同请求摘要时复用。
已完成目录重判不收费。强制结束时确认进程已退出才能清除 writer.lock。保留原始 attempt 文件。
无效输出或多模型结果保留并以非零退出码提示。校验结果不代表重新跑了一次模型。
打包前检查响应内容，确认不含敏感信息，只选择实验目录。

```powershell
Remove-Item Env:DASHSCOPE_API_KEY
Compress-Archive -Path evals/runs/c-smoke,evals/runs/c-target -DestinationPath evals/runs/r31-pilot.zip
Compress-Archive -Path evals/runs/e-smoke,evals/runs/e-dev -DestinationPath evals/runs/r11-dev.zip
```

## 纯离线复现

默认无需 TEA checkout。若带 tea 臂，按 [原指南](../campaign.md) 取固定 46aace9 的可信工作树。
下列离线命令使用新目录；全量矩阵与仓库汇总一致。R1.1 离线只跑规则，不能用于比较提示。

```powershell
python -m evals.next.run offline --study r31 --split pilot --arms legacy C0 C1 C2 C3 C4 C5 --output evals/runs/c-local
python -m evals.next.run offline --study r31 --split all --arms legacy C0 C1 C2 C3 C4 C5 tea --tea-root ../tea-r3-pin --output evals/runs/next31
foreach ($part in 'smoke','dev','holdout') {
    python -m evals.next.run offline --study r11 --split $part --arms base --output "evals/runs/next11-$part"
}
foreach ($seed in 17,47,71) {
    python -m evals.next.hook_cost "evals/runs/hk$seed" --seed $seed --blocks 400
    python -m evals.next.race "evals/runs/race$seed" --seed $seed
}
python -m evals.next.release build evals/runs/current-summary
```

hook_cost、race 添加 --audit 可重判本地目录。不要同时跑压测和其它密集任务。
R5.1 不需 API。真人部分本轮只保留个人实验设计。
