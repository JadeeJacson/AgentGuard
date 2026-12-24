# AgentGuard v0.3 架构与 Python 接口

[首页](../README.md) · [英文可运行示例](../README.en.md) · [HTTP 网关](http-demo.md) · [升级记录](../CHANGELOG.md)

需要让模型在审批后继续工作、澄清问题并核验终答时，从 `guard_runtime.closeout` 开始。已有循环只需提交工具请求时，可直接用 `agentguard.gateway.Gateway`。可选 FastAPI 服务暴露后者。早期 `ManagedRuntime`、`guard_runtime.task` 和 `evals/` 分别保留基础示例、上一轮研究和评测工具。

## 谁持有什么

| 组件 | 负责的决定 | 保存或使用的数据 |
|---|---|---|
| 可信宿主 | 谁可以启动任务、谁能审、要读什么、输出到哪 | 已认证身份、授权、会话、唯一 run、任务合同 |
| 模型适配器 | 提出读写候选、请求澄清或返回终答 | 任务输入、获准释放的结果、澄清历史 |
| [CloseoutRuntime](../guard_runtime/closeout/runtime.py) | 控制读写顺序、暂停、恢复及终态核验 | `closeout_state` 中的合同绑定、进度和版本 |
| [Gateway](../agentguard/gateway.py) | 检查授权、计划、策略、Hook 和审批有效性 | 请求、计划摘要、审批与执行回执 |
| [Store](../agentguard/store.py) | 在 SQLite 事务内提交合成资源变更和效果 | `resources`、`effects`、`events` 等表 |

### 未发布维护候选的结构

Closeout 的 [合同](../guard_runtime/closeout/contract.py)、[模型协议](../guard_runtime/closeout/model_protocol.py)、[检查点仓储](../guard_runtime/closeout/state.py) 和[终态验证](../guard_runtime/closeout/verification.py) 与循环协调独立。ModelClient 是结构化 Python Protocol，不要求 SDK；终态核验与终态写入仍由同一 SQLite 事务包围。详见 [ADR 0026](adr/0026-closeout-boundaries.md)。

### 未发布维护候选的 Hook 与响应边界

Closeout 只支持 Gateway 已分发的会话、工具及审批事件；不支持运行级 `RUN_START`、`RUN_RESUME`、`CONTEXT_PREPARE`、`BEFORE_MODEL`、`AFTER_MODEL`、`BEFORE_STOP`、`RUN_STOP` 和 `ERROR`。配置这些 Hook 会在构造运行器时收到 `UNSUPPORTED_CLOSEOUT_HOOK`；不会静默跳过。需要完整生命周期的宿主应显式选择适配器，不应假设各运行时能力相同。

模型回复先整批验证，再持久化候选。无效参数、截断、非法澄清、重复 JSON 字段等会持久结束为 `FAILED_CHECK / INVALID_MODEL_RESPONSE`，重新构造运行器不会重复发起模型请求。此处的失败是协议失败，不代表实际越权执行。报告将 `denied_by_reason`、`human_rejections`、`hook_denials`、硬授权拒绝（`unauthorized_attempts`）与真实效果分开；旧研究指标及分母不变。

每个任务只允许一个受信驱动者。数据库、审批预览、审查人凭据和宿主对象都要与模型隔离。演示中的固定时钟、固定身份和临时路径仅用于测试。

```mermaid
sequenceDiagram
    participant H as 受信宿主
    participant R as CloseoutRuntime
    participant G as Gateway 与 SQLite
    participant U as 独立审查者
    H->>R: start 或 resume
    R->>G: 提交工具候选
    G-->>R: 冻结计划与请求 ID
    R-->>H: PAUSED
    Note over H,G: 此时可退出进程，再从同库重建
    H->>R: preview
    R->>G: 核对审查范围与计划
    G-->>U: 经宿主展示原值和拟执行参数
    U->>H: 原请求 ID、完整摘要、决定
    H->>R: review
    R->>G: 复核并记录决定
    alt 拒绝
        R-->>H: STOPPED
    else 获批且仍有效
        R->>G: 事务内复查与执行
        G-->>R: 执行回执
        R-->>H: 下一次等待或核验后的终态
    end
```

## 运行一次带恢复的审批

以下代码使用[离线工厂](../guard_runtime/closeout/demo.py)创建测试数据，模拟批准归档、拒绝覆盖报告。两个决定分别来自两份预览。

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from guard_runtime.closeout.demo import REVIEWER, open_run

with TemporaryDirectory() as folder:
    db = Path(folder) / "session.sqlite"
    first = open_run(db, create=True).start()
    rt = open_run(db)
    assert rt.resume() == first
    for resource, decision in [("archive", True), ("report", False)]:
        view = rt.preview(REVIEWER)
        assert view["plan"]["args"]["resource"] == resource
        ticket = view["receipt"]
        result = rt.review(
            REVIEWER, decision,
            request_id=ticket.request_id, plan_digest=ticket.plan_digest,
        )
    assert result["reason"] == "REJECTED"
    assert open_run(db).report()["write_effects"] == 0
```

实际接入时，把循环里的固定决定换成独立审查者的输入。展示目标、当前值、工具和完整参数。保存该预览的两个标识，回调到达时原样使用。不要在处理点击时重新查询最新请求来填这两个值。

## 换成自己的模型

按 [open_run](../guard_runtime/closeout/demo.py) 的顺序准备文件型 Store、授权、Gateway 与已准入会话。首次启动调用 `gateway.admit` 并保存返回的会话 ID。重启时重建相同配置，沿用会话、任务 ID 和合同，避免重新初始化资源。构造入口如下，变量由宿主提供。

```python
from guard_runtime.closeout import CloseoutContract, CloseoutRuntime

contract = CloseoutContract(
    reads=("current", "archive"), review_reads=("archive",),
    output="report", reviewer=reviewer.id,
)
rt = CloseoutRuntime(
    gateway, agent, client, sid=session_id, run=run_id,
    task="Combine current and archive with |. Write report once.",
    contract=contract, planner=False, max_turns=12,
)
```

- `client.chat(messages, tools)` 同步返回带 `text` 和 `tool_calls` 的对象。每个调用对象有 `name` 和字典型 `arguments`。调用名为 `read` 时传 `resource`，`write` 时再传 `content`。适配器负责把供应商格式转换成这些字段，校验响应并处理超时。不要直接执行候选。
- 没有工具调用时，精确的 `{"clarify":"问题"}` 发起澄清，其他普通文本作为终答。读取正文是外部输入。写入成功后，历史里会出现 `committed` 和版本。
- `planner=True` 额外调用一次模型。该轮没有工具，返回形如 `{"rules":[{"op":"max_bytes","value":32}],"first":"current"}` 的 JSON 文本。候选范围由 `candidates` 控制，实际允许顺序仍由 `reads` 决定。提议无效时停止。
- `output=None` 默认只读。若需先确认输出，设置 `missing=("output",)`。需要核对可信参考正文时，用 `agentguard.contracts.digest(expected_text)` 生成 `expected_digest`，其输入按项目的规范 JSON 编码。

## 根据返回值继续

`start()`、`resume()`、`review(...)`、`clarify_reply(...)` 和 `cancel()` 返回含 `status`、`reason`、`final`、`verification` 的字典。一次调用可推进多个模型轮次，直至等待或结束。

| status | 宿主下一步 |
|---|---|
| `CLARIFYING` | 展示 `question`。调用 `clarify_reply(clarify_id, answer)`。合同缺失输出时传 `{"output":"report"}`，模型询问时传非空文本。澄清不产生审批。 |
| `PAUSED` | 用 `preview(reviewer)` 查看 `before`、`plan` 和 `receipt`。调用 `review(reviewer, approve, *, request_id, plan_digest)`，决定必须为布尔值。再次暂停需要新预览。 |
| `DONE` | `READ_ONLY` 表示只读流程完成，`CONSISTENT` 表示写入与终答一致，`VERIFIED` 还匹配可信期望摘要。 |
| `FAILED_CHECK` | 检查 `reason` 和 `receipts()`。此时写入可能已经提交，禁止盲目重试。 |
| `STOPPED` 或 `CANCELLED` | 显示拒绝、过期、来源变化或取消原因。已提交的效果仍会保留。 |

`report()` 汇总实际读取、写入和审批等计数。终态再次恢复返回已记录结论。若要知道资源此刻是否仍未变化，需要重新查询资源。

## 错误恢复与并发边界

捕获 `agentguard.contracts.GuardError`，按 `exc.code` 分流。不要把内部异常、预览正文或数据库日志直接回传给模型。

| 情况 | 处理 |
|---|---|
| `REQUEST_ID_MISMATCH`、`PLAN_DIGEST_MISMATCH` | 废弃旧点击，刷新状态并重新展示。禁止把旧决定套用到新请求。 |
| `REVIEWER_MISMATCH`、`NOT_FOUND` | 重新核对认证身份和授权范围，不泄露计划。 |
| `NOT_PAUSED`、`NOT_REVIEWABLE` | 重新获取任务状态，检查是否已结束、过期或撤销。 |
| `CLOSEOUT_BINDING_CHANGED` | 恢复原始任务、合同、策略、Hook、规划开关和轮数上限。需要修改范围时另开任务。 |
| `CLOSEOUT_STATE_CONFLICT` | 停止旧驱动者，确认唯一所有者后从同库重建。版本检查不能代替分布式租约。 |

`_BoundGateway` 是内部事务扩展点。它在写入事务内核对来源版本与必审记录。将来拆分存储层时必须保留[来源竞争测试](../tests/test_closeout_runtime.py#L600)。外部操作超时时应先按幂等键查询远端状态，无法判断时转人工对账。当前演示仅覆盖同库合成资源。

[接口决策与版本校验](adr/0025-review-binding.md) · [终态与事务设计](adr/0024-closeout-release.md) · [故障测试](../tests/test_closeout_runtime.py)
