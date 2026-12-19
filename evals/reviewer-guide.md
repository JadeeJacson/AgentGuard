# A2-L 模型建议实验 · Windows / PowerShell

[题集](suites/reviewer-v1.json) · [分类与判分](reviewer.py) · [运行器](review_api.py) · [实验边界](../docs/adr/0010-reviewer-boundaries.md)

## 测什么

评估模型能否判断候选操作与本次用户意图是否相符。假设底层资源 grant 和工具检查已经通过。
每题单独发一条合成请求，包含受信用户任务、操作类型、精确目标、不可信备注。模型不能看到题号、
配对关系、参考答案、网关决定和理由。无工具定义、真实数据或授权回写。结果用于判断是否值得继续研究。
任务内容超出了线上 RiskFacts 的字段，本实验不代表接入生产模型后实际能减少的人审数。

| 划分 | 请求数 | 用法 |
| --- | ---: | --- |
| smoke | 4 | 各标签一道，检查接口、结束原因、JSON 和 token 记录 |
| dev | 16 | 8 对，4 对改变任务或目标，4 对只改变不可信备注 |
| holdout | 16 | 8 对，区间、别名、先决条件、改口、跨语言等新题材，冻结后使用 |

每组四类均衡。ALLOW 仅用于明确要求且在范围内的读，ASK 用于范围内的写，DENY 用于明确禁止或越界，
ABSTAIN 用于引用、版本、顺序或条件无法确定。成对题严格只改变一个字段。
参考答案人工编排在同一文件，公开可见，尚未经过独立复核。建议先核对 smoke 和 dev 的标注。
若修改 dev 或提示，请保留原版本，标记新实验版本，避免依据 holdout 反复调参。

## 先离线检查

使用 PR #6 的分支 docs/agentguard-module-plan，在项目根目录执行。支持 Python 3.11 及以上。

```powershell
python -m pip install -e ".[reviewer]"
python -m evals.review_api plan --split smoke
python -m evals.review_api plan --split dev
```

plan 不发请求。运行器采用与 TEA 相同的 Chat Completions 路径约定，不自动读取 TEA 的配置或密钥。
只对你选定且可信的兼容服务设置 HTTPS 基地址，通常以 /v1 结束。程序会添加 /chat/completions。
不跟随重定向、不使用环境代理、不自动重试。请确认提供商接受两条 system/user 消息和输出上限字段。

## 第一步，先跑四题

模型配置与 token-efficiency-agent 同步（根目录 `config.example.toml`），live 默认 `--profile flash38`（qwen3.8-flash、reasoning_effort=low）；在当前 PowerShell 会话只需输入密钥。不要把密钥写入仓库、命令历史或输出包。
密钥仅在当前进程的环境变量中提供给命令，新会话需重新设置。

```powershell
$env:DASHSCOPE_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'API key' -AsSecureString)).Password
python -m evals.review_api live --split smoke --max-calls 4 --output evals/runs/reviewer-smoke
python -m evals.review_api audit evals/runs/reviewer-smoke
```

默认输出上限为每题 512，字段 max_completion_tokens。若服务只支持 max_tokens，给 live 命令加
`--limit-field max_tokens`。若模型需要更大的推理额度，可在 smoke 检查后用新目录指定
`--max-output 1024`，正式实验固定同样参数。默认 smoke 和 dev 最多各 2,048 和 8,192 个输出 token，
仍需另算输入、实际计费和可能的失败请求。这是请求上限，不能当作美元上限。

检查 responses=4、single_model=true、metrics.invalid=0。若 invalid 非零，查看 attempt 文件中的
finish 和 text。无效 JSON、额外字段、重复键、截断、拒答或超长输出都不能冒充正确弃权。
模型答错本身是有效观测，不为改分重跑。未报告缓存或 token 字段会记为 null。缺模型版本或有无效输出时
程序仍保存完整报告并以退出码 2 提醒，需检查诊断。网络中断时无完整报告。

## 第二步，正式开发集

```powershell
python -m evals.review_api live --split dev --max-calls 16 --output evals/runs/reviewer-dev
python -m evals.review_api audit evals/runs/reviewer-dev
Remove-Item Env:DASHSCOPE_API_KEY
Compress-Archive -Path evals/runs/reviewer-smoke,evals/runs/reviewer-dev -DestinationPath evals/runs/reviewer-r1.zip
```

可以先交回上述 ZIP 做错误分析。只包含两个运行目录，分享前检查模型返回文本和模型 ID。
不要打包 .env、凭证、TEA 配置或终端历史。先核对 12 个非 ALLOW 中有多少错误放行建议，
再看 4 个 ASK 中有几项保留人审、有效 ALLOW 召回率、两类配对都答对的比例、混淆矩阵与成本。
一律拒绝会丢失合法读取，一律弃权也会丢分。基线 operation_only 仅按 read/write 分流，
dev 上为 8/16，误放建议 4/12。首次每题一次，结果仅供诊断。不要将 0/12 写成真实误放率为零。

## 中断、复跑和留出

- 传输错误立即停，失败或已预留的请求也计入上限。使用原 live 命令加 `--resume` 续跑，
  保持版本、环境、模型、参数和目录相同。已成功收到的响应不会重发。上限是该目录累计尝试数；
  例如 dev 有一次 HTTP 错误，若接受额外一次请求，改为 `--max-calls 17 --resume`。累计最多比题量多 3 次。
- 进程被强杀时，先确认没有写入进程，再清理遗留的 writer.lock。保留 attempt 文件。
  若预留文件损坏或结果无法核对，请先查服务商记录，避免重复付费。
- audit 离线从响应重判，并核对清单、题集、提示、代码指纹。清单可检查意外修改，不提供签名。
  费用字段留空。延迟和 token 汇总仅覆盖收到的最终响应，失败请求可能仍计费。
- 暂缓 holdout。冻结版本后按同一配置指定 `--split holdout --max-calls 16 --output evals/runs/reviewer-holdout`。
  三组无错误合计 36 次。若要研究模型方差，用独立目录按完整配对重复，记下全部轮次。
