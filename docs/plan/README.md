# AgentGuard 实现路线

> 历史提案：保留原 15 模块计划和教学示例。当前待评审路线见 [V1 设计](../v1/README.md)；Hooks、审批和 Runtime 适配优先，容器放到最后。

[回到仓库](../../README.md) · [设计草案](../design.md)

假设你让 Agent 读取两笔金额为 7 和 11 的订单，更新一份已有日报。模型写对了合计 18，但用户在审批期间刚好手改了日报。**这时即便收到了“同意”，AgentGuard 也应保留用户刚改的版本。** 下面用这一个任务把权限、审批、并发、隔离和评测串起来。

这里是实现提案。文中路径、阈值和候选方案供讨论。当前可运行的是三个独立教学脚本，产品模块和工程验收仍待实现。所有实验只用合成数据。

## 第一次动手

在仓库根目录打开 PowerShell，使用 Python 3.11 或更高版本。以下三个命令只用标准库，无需模型密钥，第三条默认只打印计划。

```powershell
python docs/plan/examples/replay.py
python docs/plan/examples/claim_once.py
python docs/plan/examples/docker_probe.py
```

| 想弄懂的事 | 先看哪一处 | 最小练习 |
|---|---|---|
| 调用如何被拦住 | [策略](02-policy.md) 与 [Hooks](04-hooks.md) | 只改新增报告的字节数，观察是否进入审批，核对假执行器计数 |
| 两次同意会不会写两次 | [审批](03-approval.md) | 两条连接同时争同一个请求，解释为什么结果是 `[0, 1]` |
| 沙箱究竟在限制什么 | [Windows 入门](05-sandbox.md) | 先看预览中的参数，再在 Docker Desktop 里运行固定算例 |
| 怎样接到自己的 Agent | [网关与适配](01-gateway.md) | 在一次受管调用中标出客户端最后一次接触参数的位置 |
| 怎样判定真的安全执行过 | [运行记录](06-runtime.md) 与 [评测](07-evaluation.md) | 给判分器一条“日志显示拒绝但文件变了”的反例 |

## 先看一条完整路径

三个受管工具各有独立权限。`read` 取授权数据，`summarize_orders` 在固定任务中计算，`write` 提交报告。调用者可以只用其中一个。批准计算不授予写报告的权限。

```mermaid
flowchart TD
    A["Agent 或脚本"] --> B["网关确认身份与任务"]
    B --> C["生成固定操作计划"]
    C --> D["策略和前置 Hook"]
    D -->|deny| R["拒绝并记账"]
    D -->|ask| P["等待审批"]
    P -->|拒绝或过期| R
    P -->|批准| E["复核并领取执行权"]
    D -->|allow| E
    E -->|文件操作| F["受管工作区"]
    E -->|固定计算| G["Docker 执行器"]
    F --> H["检查结果与副作用"]
    G --> H
    H --> I["记录状态并返回受限结果"]
```

图中省略了异常边。任何执行前检查失败都不能进入执行器。执行后发生异常要核对副作用，不能把已发生的写入记成拒绝。所有关键状态迁移都在本地留痕。

## 15 个模块分别负责什么

模块编号用于追踪职责和测试。起步时可以把相邻模块放进同一个 Python 文件，按职责拆函数。先保持一个代码库。

| 模块及拟定位置 | 需要写出的接口和输出 | 第一条验收条件 |
|---|---|---|
| [M01 客户端与网关](01-gateway.md) `gateway.py` | `submit(call, identity) → Receipt`，把请求交给唯一执行路径 | 一次受管调用不会再在客户端执行 |
| [M02 身份与任务](01-gateway.md) `grants.py` | `load_grant(principal, task) → Grant`，返回任务范围、版本与有效期 | 另一个会话不能获取本任务的结果 |
| [M03 工具定义与校验](01-gateway.md) `registry.py` | `parse_call(raw) → TypedCall`，固定工具、字段、类型及大小 | 自报角色、未注册工具、额外字段均不能入队 |
| [M04 资源与计划](01-gateway.md) `planner.py` | `build_plan(call, grant) → Plan`，绑定资源、版本、数据摘要和后端 | 计划只引用服务端资源编号，不接受主机路径 |
| [M05 授权策略](02-policy.md) `policy.py` | `decide(facts, policy) → Decision`，给出三态、规则编号和原因码 | 同一输入同一版本可重放，冲突时禁止项优先 |
| [M06 审批与幂等](03-approval.md) `approvals.py` | `review`、`claim`、`cancel`，绑定批准内容，原子领取 | 修改参数、超时或重复领取均不能复用原批准 |
| [M07 Hooks](04-hooks.md) `hooks.py` | `restrict`、`veto`、`observe`，按阶段限制或观察 | 失败的必要检查会阻止执行，观察者无法扩大权限 |
| [M08 执行调度](06-runtime.md) `worker.py` | `claim_next → run → reconcile`，管理并发、截止时间和恢复 | 结果未知的外部写入不会自动重跑 |
| [M09 受管工作区](06-runtime.md) `workspace.py` | `read_snapshot`、`publish_if_version`，读快照并有条件发布 | 原版本已改变时不覆盖 |
| [M10 容器执行器](05-sandbox.md) `docker_runner.py` | `prepare → create → start → inspect → remove` | 缺少 Docker 时固定计算失败，不转交本机 Python |
| [M11 结果与数据边界](06-runtime.md) `results.py` | `validate_result → release`，校验类型、体积、可见范围 | 原始错误流和未授权正文不会进入模型上下文 |
| [M12 审计与指标](06-runtime.md) `events.py` | `append_event`、`export_metrics`，关联决策、审批、执行和回收 | 能按请求编号回答“谁批准、是否执行、实际改了什么” |
| [M13 持久化与服务](03-approval.md) `store.py`、`api.py` | SQLite 事务、FastAPI 路由、恢复与查询 | 服务重启后待审批请求仍然等待 |
| [M14 评测与回放](07-evaluation.md) `evals/` | `run_case → evidence → grade`，按配置配对比较 | 识别误拒、越权、重复执行、证据缺失四类不同结果 |
| [M15 配置与发布](02-policy.md) `profiles.py` | `load → validate → snapshot`，给策略、Hook 和运行限制统一编号 | 未知配置启动失败，版本变化后旧审批失效 |

## 实现顺序

按能演示的结果切分。每阶段能独立验收，遇到失败就保留最小复现输入。这些工作块没有预设完成日期。

| 阶段 | 主要改动 | 可以现场演示什么 |
|---|---|---|
| S0 理解流程 | 跑两个离线练习，画出一次请求 | 解释“需要问人”和“已执行”的区别 |
| S1 单进程最小网关 | M01–05、M07 的前置检查、M14 的假执行器 | 用一个函数处理读取、创建、覆盖和越界，证明待审批调用数为零 |
| S2 持久化审批 | M06、M09、M12、M13 的本地存储 | 展示差异、拒绝、批准、重复点击、文件被改、重启恢复 |
| S3 接入服务 | M01、M02、M08、M11、M13 的 API | Agent 和审批人用不同身份完成一次操作，断线后按编号查回结果 |
| S4 固定容器任务 | M10、M08、M11 | 计算 18，验证只读、网络、超时、回收，再独立提交写请求 |
| S5 联调与选型 | M07、M12、M14、M15 和客户端适配 | 同一组任务比较三种策略，展示一条失败轨迹和修复后的对照 |

**建议的第一版交付**是 S1 到 S4 的一条真实路径，加上每阶段自己的测试。S5 扩展端到端对照。先保留单机、单服务、一个工作进程，不急着增加集群、任意命令、多代理互信或通用插件市场。

## 项目边界

- 可信部分包括本地管理员配置、会话验证、网关、执行器、受控镜像和存储。模型输出、工具参数、文件正文和工具返回都要先校验。部署前需检查客户端是否仍能通过其他工具触及同一资源。
- 教学用同进程脚本能证明控制流。验证权限隔离需要把客户端和受保护资源分开，移除客户端直接访问资源、数据库与 Docker 的能力。
- 首版只运行预审过的固定计算。多租户强隔离、任意不可信程序和宿主机管理员失陷不在这版验收范围内。
- [Token Efficiency Agent](https://github.com/JadeeJacson/token-efficiency-agent) 继续维护模型循环和研究平台。AgentGuard 独立定义网关协议、执行边界和验收证据。两者通过适配器联调。

[下一篇 · 一个请求怎样进入网关](01-gateway.md)
