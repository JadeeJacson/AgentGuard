from fastapi.testclient import TestClient
from agentguard.fixtures import fixture, AGENT, REVIEWER, GRANT
from agentguard.service import create_app

A="fixture-agent-token-000000000"
R="fixture-review-token-00000000"
def auth(token):return {"Authorization":"Bearer "+token}


def test_http_review_boundary(tmp_path):
    g=fixture(tmp_path/"api.sqlite")
    c=TestClient(create_app(g,{A:AGENT,R:REVIEWER}))
    assert c.post("/v1/sessions/admit",json={"grant_id":GRANT}).status_code==401
    assert c.post("/v1/sessions/admit",json={"grant_id":GRANT,"role":"admin"},headers=auth(A)).status_code==422
    sid=c.post("/v1/sessions/admit",json={"grant_id":GRANT},headers=auth(A)).json()["session_id"]
    intent={"session_id":sid,"run_id":"run","tool_call_id":"call","client_request_id":"id",
            "tool":"write","args":{"resource":"report","content":"approved"}}
    r=c.post("/v1/requests",json=intent,headers=auth(A)).json()
    assert r["state"]=="PENDING"
    base="/v1/requests/"+r["request_id"]
    assert c.get(base+"/preview",headers=auth(A)).status_code==404
    assert c.get(base,headers=auth(R)).status_code==404
    preview=c.get(base+"/preview",headers=auth(R)).json()
    assert preview["before"]=="old" and preview["plan"]["args"]["content"]=="approved"
    body={"plan_digest":r["plan_digest"],"approve":True}
    assert c.post(base+"/review",json=body,headers=auth(A)).status_code==404
    assert c.post(base+"/review",json=body,headers=auth(R)).json()["state"]=="READY"
    assert c.post(base+"/execute",headers=auth(A)).json()["state"]=="SUCCEEDED"
    assert c.get(base,headers=auth(A)).json()["result"]=={"version":2}
