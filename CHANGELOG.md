# AgentGuard 变更记录

## Unreleased · maintenance candidate

- Closeout rejects unsupported lifecycle hooks rather than silently accepting them.
- Malformed model replies and invalid legacy queued candidates terminate durably before dispatch. Finite reply bounds and clarification validation apply to the entire response.
- Runtime denial reasons distinguish authority rejection, Hook rejection and human refusal; archived study results remain unchanged.
- Extract trusted task contract, model-response protocol, checkpoint store, and read-only terminal verification from the driver. New source manifests include all runtime components.
- Offline regressions validate these changes. No new live-model measurements or release tag.

## v0.3.0 · 2026-12-23

一次归档审批的重复点击，可能在下一次暂停时被当成写入审批。这个版本让审查者看到的计划和最终提交的决定保持一致。

### Python 接口迁移

`CloseoutRuntime.review(reviewer, approve)` 的旧签名已移除。展示预览时保存 `receipt`，回调时传回同一份请求 ID 和完整摘要。以下片段中的 `decision` 来自独立审查者。

```python
view = rt.preview(reviewer)
ticket = view["receipt"]
# Show view["before"] and view["plan"] to the reviewer, then collect decision.
result = rt.review(
    reviewer, decision, request_id=ticket.request_id, plan_digest=ticket.plan_digest
)
```

收到 `REQUEST_ID_MISMATCH` 或 `PLAN_DIGEST_MISMATCH` 时丢弃旧决定。重新展示当前计划，请审查者重新决定。底层 Gateway 和 HTTP 路由保持兼容。检查点继续使用 closeout-v2。

### 运行和验证

- [中英文入口](README.en.md)、[设计复盘](docs/lessons.md)、[接入指南](docs/integration.md)和离线动画覆盖两种审批结局。
- 包和 OpenAPI 共用版本号。历史研究与当前发布分别校验源码指纹，保留旧汇总。没有新增在线模型成绩。
- 支持单机单驱动者、受信宿主和 SQLite 合成文档。外部工具隔离、多驱动恢复和跨服务幂等需独立实现。

早期 v0.2 指[研究预览](docs/adr/0019-freeze.md)，v0.1.2 指基础复审里程碑。
