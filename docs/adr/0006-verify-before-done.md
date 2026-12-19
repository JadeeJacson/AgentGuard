# ADR 0006 — 检查、CI 与验收证据独立于模型
状态：决策采纳（2026-12-19）

## 依据
[Lydia Hallie, Rethinking Claude Code best practices, 2026-12-16](https://claude.dev/blog/rethinking-claude-code-best-practices/)
倡导将硬规则移出软提示，并让确定性检查和每个 PR 的独立 CI 承担验收。
文中提醒 Hook 的故障与业务检查失败不同，Hook 本身也可能在沙箱外运行。
自动审批是风险减缓而非授权或隔离的替代品。

## 决策
同一 Python check entrypoint 运行单测与确定性验收，对照独立 SQLite effect/资源 oracle。
Stop gate 只能影响完成声明；不替代 CI，失败不得假报完成。PR 下的检查不访问真实环境或 deploy secrets。
不将提示或模型日志作为执行正确性证据。CI 失败不合并；分支规则由用户在 GitHub 配置，
不擅自更改保护设置。测试、工作流、check 脚本属于关键验收代码，代码作者需要复核变化。

## 限制
此轮不配置真实部署、权限规则集或自动合并。远端 CI 是否触发和通过以实际运行结果为准。
