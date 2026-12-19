# ADR 0002 — 确定性授权与事务执行
状态：已实施 reference foundation（2026-12-19）

## 决策
服务端身份与 grant 为 authority；原始工具只接受受控资源 ID，拒绝任意 shell、网络和宿主路径。
policy hard-deny 先于 Hook/自动 reviewer；ASK/ALLOW 只表示候选状态。冻结 plan 绑定主体对应
session、工具/资源/内容、resource/grant/policy/hook/tool version、deadline 和 digest。
执行前复核，在 SQLite BEGIN IMMEDIATE 内领取、条件写和记录 effect，原子提交。
日志存摘要，不存模型可见的秘密正文；资源 label 与当前 grant/policy 检查后释放。

## 特别限制
真实副作用是 SQLite 合成文档的读写，不是宿主文件/Docker/网络。选择这一边界是为了一个事务能
确定地核验状态/效果并测试恢复；因此不能把它的 exactly-once 性质推广到外部工具。
外部 worker/outbox、持久 UNKNOWN 对账、OS 隔离均未实现；当前事务失败回滚，不能误报外部对账。
管理员可直接访问 DB，本地任意脚本不在威胁模型内。服务 token 只供本地演示，
无 TLS/OIDC/生产 RBAC/网络边界保证。代码签名、隔离、数据去向策略也未产品化。
不应将有真实敏感数据或凭证的模型连接到这一演示。

## 验收
并发、资源版本变化、拒绝、重放、过期、撤权、私有结果不释放、事务故障回滚。
