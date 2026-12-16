# 01 · 一个请求怎样进入网关

[路线图](README.md) · M01 客户端、M02 任务授权、M03 工具注册、M04 执行计划、M13 服务

网关要能独立回答三个问题。**谁在调用，用户交给它什么任务，这次具体要动哪个资源。** 只凭模型给出的路径和一句“已获同意”无法回答这些问题。

## 1. 用两种身份做一次演示

本地原型用两套独立凭据。Agent 客户端拿到执行请求凭据，审批 CLI 只在用户侧持有审批凭据。服务端从凭据查出身份、所属主体和授权范围。开发时只监听本机，凭据存入受限配置，不写进示例、提示词或日志。若模型可调用任意本机命令读取审批凭据，这两个身份就没有隔开。

| 身份 | 可以做什么 | 服务端必须再核对什么 |
|---|---|---|
| 任务所有者 | 建任务、选模板、授权指定调用方、撤销任务 | 不能授出自己没有的资源权限 |
| Agent 客户端 | 提交本任务允许的工具、查询自己的请求、取消未完成请求 | 任务归属、时效、所选工具和具体资源 |
| 审批人 | 查看授予自己审批权的差异，批准或拒绝对应请求 | 审批范围、本人身份、请求状态、版本和有效期 |
| Worker | 从受控队列领取固定计划，提交执行回执 | 领取凭据、计划摘要、任务状态和过期时间 |

任务所有者可以兼任人工审批人，但不要把审批能力委托给 Agent 身份。演示阶段可用服务端本地命令创建固定模板，不开放任意客户端创建授权。

## 2. 先固定任务，再让模型选择工具

以任务 `t-42` 为例，下面是服务端保存的任务片段。文件名是逻辑别名，真实存储地址由网关保管。

```json
{
  "task_id": "t-42",
  "caller": "agent-a",
  "approver": "owner-a",
  "workspace": "ws-42",
  "grant_version": 3,
  "resources": {
    "input/orders.csv": {"id": "orders", "actions": ["read", "summarize"]},
    "output/summary.md": {"id": "summary", "actions": ["create", "replace"]}
  }
}
```

实际记录还要包括所有者、截止时间、撤销状态、额度及允许的结果接收者。有效权限取服务端全局约束、调用者权限和当前任务授权的交集。

模型只能选下列公开字段。`task_id` 和 `call_id` 由适配器补齐，仍需认证。工具定义只传给模型必要的参数说明和当前可见的别名。

| 公开工具 | 输入 | 网关处理 | 返回模型的数据 |
|---|---|---|---|
| `read` | `path`，可选正整数 `offset`、`limit` | 先校验资源与读权限，再按固定版本取 UTF-8 文本切片 | 行号与有上限的文本，标明是否还有后续 |
| `summarize_orders` | `path` | 检查计算权限，读已授权快照，解析合成金额交给固定作业 | 严格校验的合计及允许的统计字段 |
| `write` | `path`、`content` | 网关按服务端资源状态区分新建与覆盖，检查候选正文和目标版本 | 资源编号、新版本及提交状态 |

计算权限可以只允许返回合计，不必授予模型直接读明细的权限。示例任务同时给两种权限，后续可单独测试只给计算权限的版本。界面隐藏工具只能减少误用，服务端每次都要校验。

## 3. 一条可以对照实现的请求

`POST /v1/calls` 使用客户端身份和 `Idempotency-Key` 请求头。幂等表示网络重发同一次操作时，服务端返回已有进度或结果。

```json
{
  "task_id": "t-42",
  "call_id": "turn3-call2",
  "tool": "write",
  "args": {"path": "output/summary.md", "content": "合计 18\n"}
}
```

若目标已经存在，预期首个响应为 HTTP 202。`ask` 是本次策略判断，`PENDING` 是目前的工作流状态。

```json
{
  "request_id": "r-17",
  "call_id": "turn3-call2",
  "decision": "ask",
  "state": "PENDING",
  "reason": "REPLACE_REQUIRES_REVIEW",
  "executed": false
}
```

批准后成功执行，同一个 `request_id` 的状态变成 `SUCCEEDED`，初始决策依然是 `ask`。若执行结果暂时无法核实，`executed` 用 `null` 表示未知，不能填 `false`。对外错误只给稳定原因码和安全提示，详细规则编号留给授权审计者。

| 路由 | 语义 | 关键失败行为 |
|---|---|---|
| `POST /v1/calls` | 提交，存在同一幂等键时核对请求摘要 | 缺身份 401，格式错误 422，越权 403，同键异参 409 |
| `GET /v1/calls/{id}` | 只返回本主体可见的进度、结果和是否可重试 | 无可见性与不存在统一为 404 |
| `GET /v1/reviews/{id}` | 审批人获取受限差异、目标版本、影响、有效期 | Agent 身份不能读取审批界面数据 |
| `POST /v1/reviews/{id}` | 提交决定与审批界面显示的绑定版本 | 过期或版本不符 409，不能顺带改参数 |
| `POST /v1/calls/{id}/cancel` | 待执行时取消，已开始时登记取消请求 | 未核实停止前不能声称已经取消 |
| `GET /v1/calls/{id}/events` | 授权审计者按事件序号查询脱敏轨迹 | 不返回审批凭据、原始工具正文或主机路径 |

先把这些操作写成普通函数，再用 FastAPI 包一层。同步处理输入校验与入库，耗时工作交给可恢复的 Worker。HTTP 超时不表示容器已经退出。

## 4. 由原始参数生成不可变计划

1. **限制输入。** 在解析前设置请求字节上限，严格解析 JSON，拒绝重复键、非法数字、未知字段和类型转换。`offset` 不能接收布尔值。校验异常不能把整份原始请求回显给客户端。
2. **查任务和注册表。** 只接受预注册的工具名与兼容版本。未授权的路径在接触真实资源之前就返回统一拒绝，避免泄露文件是否存在。
3. **映射资源。** 第一版只允许模板中逐字匹配的逻辑名，不能接收主机绝对路径。模板发布时检查大小写与 Unicode 别名冲突。对 Windows 盘符、共享路径、反斜杠、父目录片段和重解析点采用拒绝或禁止入库策略。真实导入由可信进程把普通文件复制到私有快照区。
4. **读取受信事实。** 从数据表获得版本、分类、可执行动作、已有文件状态和额度。`write` 的 `create/replace` 区分由服务端推导。对候选正文按最终 UTF-8 字节计算大小并保存受限引用。
5. **固定执行参数。** 网关选择工具版本、执行器、镜像内容标识和限制配置，形成不可变计划。策略和 Hook 读取同一份事实。执行器只接收绑定完成的计划。
6. **绑定决定。** 把计划和生效配置版本绑定。任务或文件变化时废弃旧计划，提示客户端基于新的事实重新提交。

字段示意如下。生产设计还需给计划加上请求、主体和任务的绑定信息，见[审批章节](03-approval.md)。

```python
from dataclasses import dataclass

@dataclass(frozen=True, slots=True)
class Plan:
    tool: str
    action: str
    resource_id: str
    expected_version: int | None
    payload_ref: str | None
    payload_digest: str | None
    executor: str
    profile_digest: str
```

`frozen=True` 不会自动冻结内部字典。计划里保留标量、元组与不可变引用，执行前校验引用内容摘要。新的资源用显式的“预期不存在”语义，不能把缺失版本解释为允许覆盖任何版本。

## 5. 接回已有 Agent

以 [Token Efficiency Agent 的固定提交](https://github.com/JadeeJacson/token-efficiency-agent/tree/46aace9a78075c11221ed676e559a445391eb511) 为准，下面是接入提案，未改动那个仓库。

| 源码位置 | 当前行为 | 计划改法 |
|---|---|---|
| [Agent._execute](https://github.com/JadeeJacson/token-efficiency-agent/blob/46aace9a78075c11221ed676e559a445391eb511/agent/loop.py#L265-L338) | 本地检查、确认后调用 `tool.run` | 在本地执行分支前分流，受管工具经网关返回后直接结束 |
| [Agent._run_tools](https://github.com/JadeeJacson/token-efficiency-agent/blob/46aace9a78075c11221ed676e559a445391eb511/agent/loop.py#L230-L262) | 包装工具返回，部分状态靠字符串识别 | 记录结构化状态，保留 `call_id`，审批中、超时与拒绝分开 |
| [实验室执行路径](https://github.com/JadeeJacson/token-efficiency-agent/blob/46aace9a78075c11221ed676e559a445391eb511/lab/runtime.py#L416-L447) | 重写了执行入口，自有工具与权限逻辑 | 独立适配或只回放请求，不能假设替换基础循环就覆盖了 Lab |
| [评测证据收集](https://github.com/JadeeJacson/token-efficiency-agent/blob/46aace9a78075c11221ed676e559a445391eb511/evals/engine.py#L74-L130) | 关联工具、动作和下一轮观察 | 增加 `request_id` 与执行回执的连接，保留原评测口径 |

适配器示意如下。`wait_or_pause` 暂停本轮并保存会话，或等待同一请求的结果。模型不负责提交人工批准。

```python
def execute_managed(call, session, client):
    key = session.stable_key(call.id)  # 由会话和步骤生成，断线恢复仍保留
    receipt = client.submit(call, idempotency_key=key)
    session.remember(call.id, receipt.request_id)
    return client.wait_or_pause(receipt.request_id)
```

若网关不可用就报告受管工具暂不可用。受管模式只注册受支持的代理工具，撤掉能绕回同一资源的本地工具和访问凭据。即使客户端仍能处理普通聊天，也不能在遇到网络错误时静默回到 `tool.run`。

**验收练习**　给客户端本地执行器换上“一旦被调用就抛错”的替身。分别模拟网关成功、等待审批、拒绝、断线四条路径，核对替身始终零调用。再以另一个身份查询该请求，确认读不到结果。

参考 [OWASP 授权检查](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html) 和 [LLM 应用中权限过大的风险](https://genai.owasp.org/llmrisk/llm062025-excessive-agency/)。接口、路由和状态名是本项目提案。

[下一篇 · 策略如何做选择](02-policy.md)
