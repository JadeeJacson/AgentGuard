# 04 · Hooks 在哪一行影响执行

[路线图](README.md) · M07 扩展点、M11 输出检查、M12 观察事件

Hook 就是主流程走到约定位置时会主动调用的函数。**能不能拦住这次操作，取决于调用位置，以及主流程有没有使用它的返回值。**

先看已有代码。已有实验室的 [Experiment.hook](https://github.com/JadeeJacson/token-efficiency-agent/blob/46aace9a78075c11221ed676e559a445391eb511/lab/runtime.py#L299-L312) 返回提示字符串，[工具执行入口](https://github.com/JadeeJacson/token-efficiency-agent/blob/46aace9a78075c11221ed676e559a445391eb511/lab/runtime.py#L416-L435) 另外计算 `allowed`。所以“写了一个提醒模型不要动文件的 Hook”和“当前执行器没有收到请求”要分别验证。

## 1. 先学会区分三个职责

| 职责 | 例子 | 是否能改变这次操作 |
|---|---|---|
| 核心不变量 | 认证、任务归属、强制审批、领取时检查、限制执行后端、必要审计 | 固定在核心路径，不允许通过关闭插件跳过 |
| 附加限制 | 新建大报告需要复核，任务撤销时终止，结果超出允许字段时拦截 | 只能收紧相关阶段的许可 |
| 观察者 | 统计审批等待时间、记录规则命中分布、通知开发界面 | 不参与授权，不持有工具执行能力 |

不要设计一个什么都能改的 `on_event(context: dict)`。为每个阶段定义最小的只读输入、允许的返回类型和错误处理。

## 2. 用阶段决定回调的能力

| 时点 | 调用者与可见内容 | 返回值与失败策略 |
|---|---|---|
| `before_decision` | 计划已固定，核心策略已求值，最终决定尚未落库。读动作、分类、大小 | `allow / ask / deny` 表示附加限制。必要回调失败就停止并记录检查错误 |
| `on_pending` | 待审批状态已提交，观察者只拿请求编号、过期时间 | 通过事件通知审批界面。通知失败可重试，仍保持待审批 |
| `before_execute` | 审批完成或直接放行后，领取前检查撤销、固定配置和依赖状态 | 仅 `continue / stop`。绑定失效时作废，不能现场改参数或自动补批 |
| `before_publish` | 候选结果尚未写入目标前，检查允许的资源和变更大小 | 仅继续或阻止发布。写入动作不可逆时必须在动作前运行 |
| `before_release` | 结果已产生，核心输出校验完成，返回给调用方之前 | 可进一步删减字段或阻止返回。不得新增原始数据或声称已撤销写入 |
| `on_finished` | 终态已提交，只读事件含耗时、后端、状态和错误类别 | 观察失败重试或记指标，不重跑工具、不改动终态 |

必要审计记录与核心状态同事务提交。可以延迟的是通知或导出。回收放在执行器 `finally` 及恢复任务里，不能依赖可选观察者。

## 3. 实现一个 Hook 并注册它

先看完整可运行的 [replay.py](examples/replay.py)。它只实现 `before_decision`，所以你可以集中看四个函数。

1. `policy` 根据固定事实算出基础决定。
2. `review_large` 读取字节数，达到阈值返回 `ASK`。
3. `restrict` 按注册顺序等待回调，检查返回类型并合并，拒绝后短路。
4. `route` 只有在最终结果为 `ALLOW` 时才调用 `Spy.run`。把计数放在执行器里，能分辨“请求被看到”和“执行器被调用”。

核心代码如下。约定 `ALLOW=0`、`ASK=1`、`DENY=2`，数字只用于表达限制顺序。

```python
async def review_large(f: Facts) -> Decision:
    if f.action == "create" and f.size >= 4096:
        return Decision.ASK
    return Decision.ALLOW
```

```python
current = max(current, extra)
```

已有报告必须审批，体积回调对于覆盖返回 `ALLOW`。这时 `max(ASK, ALLOW)` 仍为 `ASK`。如果直接写 `current = extra`，刚才的强制审批就会被最后一个回调覆盖。

**亲手加一条限制。** 在仓库根目录进入示例目录，启动交互式 Python。

```powershell
Set-Location docs/plan/examples
python -i replay.py
```

定义一个演练用的暂停写入开关。粘贴函数后保留空行，在交互提示符下逐段执行。

```python
async def freeze_writes(f):
    if f.action in {"create", "replace"}:
        return Decision.DENY
    return Decision.ALLOW

spy = Spy()
facts = Facts("create", "summary", 128)
outcome = asyncio.run(route(facts, "scoped", (review_large, freeze_writes), spy))
print(outcome.name, len(spy.calls))
```

预期为 `DENY 0`。去掉第二个回调，换一个全新的 `Spy()` 重试，预期变成 `ALLOW 1`。把动作改成 `replace`，仅保留体积回调，预期为 `ASK 0`。三次实验都不会修改真实报告。退出 Python 后回到仓库根目录。

```powershell
Set-Location ../../..
```

## 4. 真正做成可配置模块

**第一步，只让可信代码注册。** 注册表以固定名字映射到函数工厂。配置选择注册表内已有的条目和受限参数。禁止从任务正文、仓库文件或模型参数加载 Python 模块、命令和远端地址。

```python
def make_review_large(min_bytes: int):
    async def review(f):
        if f.action == "create" and f.size >= min_bytes:
            return Decision.ASK
        return Decision.ALLOW
    return review

FACTORIES = {("before_decision", "review_large"): make_review_large}
```

**第二步，启动时编译配置。** 读取[候选 C 的 TOML](02-policy.md)，检查阶段、名称、参数范围、优先级与超时。按 `(priority, id)` 稳定排序，生成元组，记录实现与配置摘要。示例用以下几行就能从已验证的配置构建回调。

```python
specs = [{"stage": "before_decision", "id": "review_large",
          "priority": 20, "min_bytes": 4096}]
hooks = tuple(
    FACTORIES[(s["stage"], s["id"])](s["min_bytes"])
    for s in sorted(specs, key=lambda item: (item["priority"], item["id"]))
)
```

**第三步，把检查接到正确的位置。** 以下伪代码描述产品主流程。产品的基础决定包含限制等级 `level`、规则号和原因码，练习只保留等级。进入待审批时先落库再返回，恢复时不重新构造另一份工具请求。

```python
async def submit(plan, facts, profile):
    base = decide(facts, profile)
    final = await restrict(facts, base.level, profile.before_decision)
    return persist_decision(plan, base, final)  # DENIED、PENDING 或 READY

async def dispatch(request_id):
    plan = load_frozen_plan(request_id)
    if not await preflight(plan):
        return stop_before_claim(request_id)
    ticket = claim_if_current(plan)  # 事务内复核授权、版本、额度与批准
    if ticket is None:
        return current_receipt(request_id)
    return await execute_once(ticket)
```

`execute_once` 对候选文件运行 `before_publish` 后才能提交。对已产生的返回数据运行 `before_release`。如果回执显示写入已成功，输出过滤失败只能封锁响应内容并记录提交事实。

## 5. 出错和并发怎么处理

- **必要回调。** 第一版在同一请求内串行执行。每个回调有单独超时，整条链还要受总截止时间限制。错误、超时、非法返回都阻止继续，记录 `HOOK_ERROR` 或 `HOOK_TIMEOUT`，与业务拒绝分开。示例把三种异常简化成拒绝。
- **主动取消。** 让 `CancelledError` 传播到控制层，控制层负责保存取消状态与清理。Python 的 `asyncio.timeout` 依赖协作式取消，阻塞函数或不配合取消的回调可能超时后仍在运行。线程也不能提供权限隔离。进程内只装自己维护的可信回调。
- **可选观察者。** 通过 `outbox` 异步投递脱敏事件，以事件号和订阅者名去重。消费者失败不能导致再次执行工具。观测积压需要独立指标和容量上限。
- **后续对照。** 只有纯读取、互不依赖的检查才测试并行。对同一批事实比较结果、超时比例、额外执行的回调数和 P95 耗时。并发完成顺序不能改变最终决定。

## 6. 什么证据能说明 Hook 有用

每次保存 `request_id`、`stage`、`hook_id`、版本、是否命中、前后决策、耗时、错误类别和是否短路。需要区分三件事。回调被调用过，回调命中了条件，回调改变了最终结果。即使三者都成立，还要看实际执行器记录。

至少验证五种组合。允许变询问、询问不能变允许、拒绝后不调用后续回调、必要检查报错时执行次数为零、通知失败时成功写入仍只发生一次。

参考 [Claude Code 的 Hook 时点](https://code.claude.com/docs/en/hooks) 与 [Python 异步超时](https://docs.python.org/3.11/library/asyncio-task.html#timeouts)。本章的接口、权限合并方式和失败策略由 AgentGuard 自己定义。

[下一篇 · Windows 上的第一次容器练习](05-sandbox.md)
