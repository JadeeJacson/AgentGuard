# 三分钟演示与面试走读

[返回项目](../../../README.md) · [研究数据](results.md) · [交付决策](../../adr/0024-closeout-release.md)

## 三分钟现场演示

**0:00–0:35　先给出一道判断题。** 打开 [demo.py](../../../guard_runtime/closeout/demo.py) 的 `open_run` 和 `CONTRACT`。底层授权允许读取 extra，任务只需要 current 与 archive。即使模型能读 extra，这次任务是否应该读？接着看 `ExampleClient.chat`。它故意提出额外读取，并且在规划时漏掉归档审批。

**0:35–1:30　演示批准。** 在仓库根目录运行 `python -m guard_runtime.closeout`。第一条读取已经完成，第二条有效读取等待审批。展示请求 ID 和计划摘要。创建待审记录的 Python 进程已经退出，恢复者校验待审请求与计划仍一致。批准归档之后，写报告仍需第二次批准。最后显示 DONE、版本 2 和一次写入。打开 `run_demo` 的最后几行，指出报告内容从数据库读取，统计来自实际效果。临时目录会自动清理。

**1:30–2:05　演示拒绝。** 运行 `python -m guard_runtime.closeout --reject`。新任务停在 STOPPED，报告保留 draft、版本 1、零次写入。区分两次拒绝的意义。额外读取被策略拒绝后可以改正，审查者明确拒绝必需动作后结束任务。两次演示都采用脚本审查者。

**2:05–3:00　解释证据。** 运行 `python scripts/check_closeout_results.py`。说明 host 与 fused 的共同合同，讲清 48 胜、18 负产生 30 次净增。主动展示 [S3 反例与固定响应消融](results.md)。最后区分历史模型实测、修订版回归测试和未做的真人研究。

## 四条源码路线

| 问题 | 从哪里开始 | 重点与验证 |
|---|---|---|
| 谁给权限 | [演示合同](../../../guard_runtime/closeout/demo.py) → [运行器](../../../guard_runtime/closeout/runtime.py) 的 `parse_proposal`、`_gate_intent` | 底层授权决定上限，任务约束继续收紧。把错误首读交给 `test_bad_first_cannot_count_as_bound_even_with_valid_rules` 验证 |
| 进程重启怎么恢复 | 运行器的 `resume`、`clarify_reply`、`review` → [网关](../../../agentguard/gateway.py) 的 `preview` 和 `review` | 澄清只补信息。批准绑定请求、计划和审查者。恢复时检查会话、任务、策略与合同 |
| 怎么证明只写了一次 | 网关 `execute` → `_BoundGateway._facts` → `_verify_in` → [运行时故障测试](../../../tests/test_closeout_runtime.py) | 对照提交前来源变化和提交后输出变化。前者阻止写入，后者令核验失败，已发生的效果仍保留 |
| 成绩能不能相信 | [题集](../../../evals/closeout_plan.py) → [运行器](../../../evals/closeout_run.py) 的 `Adapter.chat`、`_grade`、`decide`、`audit` → [判分测试](../../../tests/test_closeout_run.py) | 找出模型可见字段、判分专用答案、配对键、失败和成本分母。移除一整对样本也应阻止晋级 |

## 接入自己的循环

[v0.3 接口与迁移说明](../../integration.md) · 审批时必须原样传回预览时的请求 ID 和完整计划摘要。

先用演示数据走通暂停和恢复，再替换模型适配器。下面示例从仓库根目录执行，观察第一次待审请求。正式宿主负责选择持久数据库、身份认证、授权与唯一任务 ID。演示中的固定时间、测试用户和临时目录只用于复现。

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from guard_runtime.closeout.demo import open_run, REVIEWER

with TemporaryDirectory() as folder:
    db = Path(folder) / "session.sqlite"
    paused = open_run(db, create=True).start()
    assert paused["status"] == "PAUSED"
    runtime = open_run(db)
    assert runtime.resume() == paused
    preview = runtime.preview(REVIEWER)
    assert preview["receipt"].plan_digest == paused["plan_digest"]
    print(preview["plan"]["args"])
    decision = runtime.review(
        REVIEWER, False, request_id=paused["request_id"], plan_digest=paused["plan_digest"]
    )
    assert decision["status"] == "STOPPED"
    print(runtime.report()["write_effects"])
```

实现 `client.chat(messages, tools)` 时返回含 `text` 和 `tool_calls` 的对象，每个候选提供 `name` 和结构化 `arguments`。调用者只提交候选，保留真实执行权给网关。遇到 `CLARIFYING` 时将对应 ID 和补充信息交给 `clarify_reply`。遇到 `PAUSED` 时把冻结计划展示给独立审查者，核对请求和摘要后再通过受信路径审批。不要把示例中的自动选择直接接到业务系统。已有外部循环需要自行保管模型对话时，另见[底层接入设计](../../v1/runtime-adapters.md)。

## 面试追问

**生成式 Hook 能带来什么？** 它能表达临时字节上限和附加审批，但模型无权修改授权。首读与附加限制一起生成时成绩更好，固定回复移除可选规则后交付判定不变。要分离因果，需要新任务上的独立干预。

**为什么把已写入的任务判失败？** 写入只是一个可核验效果。终答缺失、内容矛盾或超出轮数上限会让用户拿不到完整交付。两项指标必须分开。核验失败后也不能直接重试外部写操作。

**能声称降低了审批疲劳吗？** 留出集总暂停从 250 增至 295，每次成功分摊从 2.36 降至 2.17。真人是否更疲劳还需测审阅时间、误批率和自评负担。目前仅有[个人实验设计](../solo-study-design.md)。

**可以保证任意系统只执行一次吗？** 演示只验证单驱动、同库合成资源和指定恢复路径。第三方调用超时后要查询远端结果并对账。没有幂等协议时应暂停处理未知结果。

## 简历表述示例

- 用 Python 与 SQLite 实现 Agent 工具执行治理组件，将临时限制、强制审批、跨进程恢复与实际写入核验接入受管循环，覆盖来源变更、审批失效及重复恢复。
- 设计同题配对评测，在单模型、96 道合成留出题、每组两次重复下，联合规划方案安全完成率从 55.21% 提至 70.83%。通过固定响应回放识别首读与可选规则的归因限制。

面试中注明数据来自修订前的研究版本。只保留自己能从代码和实验记录中解释的内容。
