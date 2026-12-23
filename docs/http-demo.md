# Local HTTP demo（合成数据）

> 此服务仅提供工具网关。需要澄清、任务级暂停恢复和终态核验时，使用 [Python 受管循环](integration.md)。

先安装 `python -m pip install -e ".[service,test]"`。启动本地 demo 只能绑定 127.0.0.1，
需要独立随机 token；不要使用下面的示例作真实凭证。

PowerShell：

```powershell
$env:AGENTGUARD_AGENT_TOKEN = [guid]::NewGuid().ToString('N')
$env:AGENTGUARD_REVIEWER_TOKEN = [guid]::NewGuid().ToString('N')
python -m agentguard.cli serve-demo --db demo.sqlite --port 8765
```

Bash：

```bash
export AGENTGUARD_AGENT_TOKEN="$(python -c 'import secrets; print(secrets.token_hex(16))')"
export AGENTGUARD_REVIEWER_TOKEN="$(python -c 'import secrets; print(secrets.token_hex(16))')"
python -m agentguard.cli serve-demo --db demo.sqlite --port 8765
```

从另一个终端（需安全地传入对应 demo token）调用：
POST /v1/sessions/admit，body {"grant_id":"fixture-grant"}；
POST /v1/requests，body 包含 session_id、run_id、tool_call_id、client_request_id、
tool、args（write 的 resource=report, content=total=18）。pending 阶段 execute 不发生效果。
reviewer GET /v1/requests/{id}/preview 并审核，POST /v1/requests/{id}/review
（plan_digest、approve）。agent POST /v1/requests/{id}/execute 后 GET /v1/requests/{id}，
成功返回 version。重启服务保留同一 DB 和身份/凭据；示例 grant 24h 过期，过期请用新 demo DB。
可在 IDE 中使用 LocalGatewayClient，由两个可信角色分别操作，不输出 token。

API 请求不接受 principal、role 或 grant 配置字段。service 和 client 是不同进程的传输路径，
并不是操作系统安全隔离证据；本地有 DB 权限的任意代码可以绕过接口，生产需独立
服务身份、资源 ACL、TLS/认证、限流、外部效果对账。进程内 ManagedRuntime 和 CloseoutRuntime
支持完整治理能力；HTTP client 是 tool-only，不能冒充全生命周期 Adapter。

## 可选 A3 scoped read

使用同一模式启动/恢复 `--policy A3_SCOPED`。独立 reviewer 可 POST
`/v1/sessions/{sid}/read-permits`，明确 body
`{"resource":"orders","max_uses":3,"ttl_seconds":60}`；返回 permit_id。
POST `/v1/read-permits/{pid}/revoke` 撤销。仅对已授权 model-labelled read 有效、
不批准 write，必要 Hook 审批优先；计数在事务领取时消费。

## 接口速查

服务在本机运行后可从 `GET /openapi.json` 获取机器可读结构。API 路由保留 `/v1` 前缀，OpenAPI 的 info.version 标明包版本。请求头为 `Authorization: Bearer <本地角色令牌>`。

| 操作 | 入口 | 关键输入 |
|---|---|---|
| 准入 | POST /v1/sessions/admit | grant_id |
| 提交 | POST /v1/requests | session_id、run_id、tool_call_id、client_request_id、tool、args |
| 查询 | GET /v1/requests/{rid} | 请求 ID |
| 预览 | GET /v1/requests/{rid}/preview | 审查者身份，返回 receipt、plan、before |
| 审批 | POST /v1/requests/{rid}/review | 预览中的 plan_digest、布尔 approve |
| 执行或取消 | POST /v1/requests/{rid}/execute 或 /cancel | 原请求 ID |
| 查事件或关闭 | GET /v1/sessions/{sid}/events 或 POST /v1/sessions/{sid}/close | 会话 ID |

`READY` 表示可以尝试执行。执行完成后查 `SUCCEEDED` 和结果版本。401 检查令牌，404 可能为资源不存在或角色不可见，409 按返回的 error 处理冲突，422 检查请求体。完整请求和响应示例见[传输层测试](../tests/test_service.py)。
