# 从 Claude Code 新实践到 AgentGuard

调研日期：2026-12-19。阅读 [Rethinking Claude Code best practices](https://claude.dev/blog/rethinking-claude-code-best-practices/)
（Lydia Hallie，2026-12-16）及其引用的 [Auto mode study](https://claude.com/resources/articles/auto-mode-default-in-claude-code)。

## 主要启示与具体落地

| 原文主题（概括） | AgentGuard 决策与本轮代码 |
|---|---|
| 减少无必要的强提示，将硬规则交给机制 | 不以提示充当权限；Policy 决策、Gateway 强制执行；Hook 不能扩大 grant |
| 自动模式减少持续人工确认 | A0/A1 对照；可选 shadow 推荐；必须人审的 write 仍需独立真实批准 |
| 不可逆行为需要确定性阻断 | hard deny 早于 Hook/审批；禁止未授权资源、未知工具、任意 shell |
| 权限与环境不同 | 只允许 SQLite 合成资源；不宣传生产强隔离；现成隔离后端后置 |
| 完成验收不能只依赖提示 | BEFORE_STOP gate、tests、独立 effect oracle、统一 check、CI |
| 独立审核测试与代码 | CODEOWNERS 文件和 PR CI；用户仍需配置 required checks/rules，新 PR 不自动合并 |
| 多长会话与编排 | 持久 checkpoint、请求幂等键、恢复；child-agent authority 以后研究 |

文章的关键价值是将人从反复干预中解放出来后，必须明确由哪个机制接管安全与质量。
它没有证明仅靠分类器或 Hook 即可保证安全。Hook 自身故障与检查未通过不同，
脚本可运行在其原本的信任边界外；因此我们当前仅接受可信的、类型化回调，
不给陌生仓库任意 Hook 执行权。

## 审批研究的参考数据

厂商公开的受控研究中，1,053 名付费受试者在合成环境工作，中间替换一条权限提示。
人工拒绝危险提示 143 / 1,053（13.6%），auto mode 阻止 937 / 1,053（89%）。
研究还报告长序列中的人工识别下降（先前有 50 次以上提示时约 5%，早期约 17%）。
这些是指定的插入事件、该厂商配置及受试者上的结果，不能解释为自然攻击发生率或普适安全保证。
其生产风险比较也基于特定被标记的流量，不应直接套用到自己的任务总体。

AgentGuard 目前的 16 场景是固定 intent + scripted reviewer，只能测审阅项目数、
强制人审保留和实际合成效果。后续若做真人试验，应预先决定任务、关键危险提示、
随机化/平衡顺序、误判标准和参与者同意，不执行真实危险操作。
reviewer 模型要比较准确性、弃权、额外 token 与延迟；不能取代确定性 grant。

## 未直接照搬的位置

- 不实现纯字符串 shell allow/deny（不能代表实际行为）。
- 不将 auto mode 本身视为授权；不实现大范围、永久隐式允准。
- 不依赖 Stop hook 自己保证所有验收，另设独立 CI。
- 不将原文使用的具体重试次数、命令和设置作为通用参数；我们的重试/期限由决策定并验证。
- 不把多 session 并发、云运行或真实容器作为首期核心。
