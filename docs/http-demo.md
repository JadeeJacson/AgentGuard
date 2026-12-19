# Local HTTP demo（合成数据）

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
服务身份、资源 ACL、TLS/认证、限流、外部效果对账。只有 reference in-process ManagedRuntime
支持完整治理能力；HTTP client 是 tool-only，不能冒充全生命周期 Adapter。

## 可选 A3 scoped read

使用同一模式启动/恢复 `--policy A3_SCOPED`。独立 reviewer 可 POST
`/v1/sessions/{sid}/read-permits`，明确 body
`{"resource":"orders","max_uses":3,"ttl_seconds":60}`；返回 permit_id。
POST `/v1/read-permits/{pid}/revoke` 撤销。仅对已授权 model-labelled read 有效、
不批准 write，必要 Hook 审批优先；计数在事务领取时消费。
