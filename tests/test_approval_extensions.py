from concurrent.futures import ThreadPoolExecutor
import pytest
from agentguard.approval import ShadowReviewer, Suggestion
from agentguard.contracts import GuardError, Intent, State
from agentguard.fixtures import fixture, AGENT, REVIEWER, GRANT
from agentguard.hooks import Hook, HookEngine, Gate, Event, Kind


def intent(sid,key,tool="read",resource="orders"):
    args={"resource":resource}
    if tool=="write":
        args["content"]="x"
    return Intent(sid,"run",key,key,tool,args)


def setup(tmp_path,hooks=None):
    now=[1000]
    g=fixture(tmp_path/"scoped.sqlite",mode="A3_SCOPED",clock=lambda:now[0],hooks=hooks)
    return g,g.admit(AGENT,GRANT),now


def test_scoped_permit_limit(tmp_path):
    g,sid,_=setup(tmp_path)
    assert g.submit(AGENT,intent(sid,"before")).state==State.PENDING
    p=g.issue_read_permit(REVIEWER,sid,"orders",1,60)
    a=g.submit(AGENT,intent(sid,"a"))
    b=g.submit(AGENT,intent(sid,"b"))
    assert a.state==b.state==State.READY
    with ThreadPoolExecutor(max_workers=2) as ex:
        results=list(ex.map(lambda r:g.execute(AGENT,r.request_id),[a,b]))
    assert sorted(x.state for x in results)==[State.STALE,State.SUCCEEDED]
    assert g.submit(AGENT,intent(sid,"after")).state==State.PENDING
    with g.store.tx() as c:
        assert c.execute("SELECT used FROM permits WHERE id=?", (p["permit_id"],)).fetchone()[0]==1
        assert c.execute("SELECT COUNT(*) FROM effects").fetchone()[0]==1


@pytest.mark.parametrize("change",["revoked","expired","scope_removed"])
def test_permit_invalidated_before_claim(tmp_path,change):
    g,sid,now=setup(tmp_path)
    p=g.issue_read_permit(REVIEWER,sid,"orders",1,60)
    r=g.submit(AGENT,intent(sid,"a"))
    if change=="revoked":
        g.revoke_permit(REVIEWER,p["permit_id"])
    elif change=="expired":
        now[0]+=61
    else:
        g.reviewers={}
    assert g.execute(AGENT,r.request_id).state==State.STALE
    with g.store.tx() as c:
        assert c.execute("SELECT COUNT(*) FROM effects").fetchone()[0]==0


def test_permit_cannot_bypass_admission_or_hook(tmp_path):
    h=HookEngine((Hook("ask","1",Event.TOOL_INTENT,Kind.GATE,lambda _:Gate.ASK),))
    g,sid,_=setup(tmp_path,h)
    with pytest.raises(GuardError,match="NOT_FOUND"):
        g.issue_read_permit(AGENT,sid,"orders",1,60)
    with pytest.raises(GuardError,match="PERMIT_NOT_AUTHORIZED"):
        g.issue_read_permit(REVIEWER,sid,"secret",1,60)
    g.issue_read_permit(REVIEWER,sid,"orders",1,60)
    assert g.submit(AGENT,intent(sid,"gate-ask")).state==State.PENDING
    assert g.submit(AGENT,intent(sid,"write","write","report")).state==State.PENDING


def test_permit_revoke_blocks_old_result(tmp_path):
    g,sid,_=setup(tmp_path)
    p=g.issue_read_permit(REVIEWER,sid,"orders",1,60)
    r=g.submit(AGENT,intent(sid,"read"))
    assert g.execute(AGENT,r.request_id).state==State.SUCCEEDED
    assert g.get(AGENT,r.request_id).result=={"content":"7\n11"}
    g.revoke_permit(REVIEWER,p["permit_id"])
    assert g.get(AGENT,r.request_id).result is None


def test_shadow_cannot_approve_write_or_hard_deny(tmp_path):
    g=fixture(tmp_path/"shadow.sqlite",mode="A2_SHADOW")
    calls=[]
    def proposal(facts):
        calls.append(facts)
        return Suggestion.ALLOW
    g.shadow_reviewer=ShadowReviewer(proposal)
    sid=g.admit(AGENT,GRANT)
    assert g.submit(AGENT,intent(sid,"deny",resource="secret")).state==State.DENIED
    assert calls==[]
    assert g.submit(AGENT,intent(sid,"ask","write","report")).state==State.PENDING
    assert len(calls)==1
    assert not hasattr(calls[0],"content") and not hasattr(calls[0],"resource")
    assert any(e["event"]=="SHADOW_RECOMMENDATION" for e in g.events(AGENT,sid))


def test_shadow_fault_abstains(tmp_path):
    g=fixture(tmp_path/"shadow.sqlite",mode="A2_SHADOW")
    def failure(_):
        raise RuntimeError("unavailable")
    g.shadow_reviewer=ShadowReviewer(failure)
    sid=g.admit(AGENT,GRANT)
    assert g.submit(AGENT,intent(sid,"ask","write","report")).state==State.PENDING
    import json
    row=next(e for e in g.events(AGENT,sid) if e["event"]=="SHADOW_RECOMMENDATION")
    assert json.loads(row["data"])["suggestion"]=="ABSTAIN"


def test_scoped_evaluation_counts_issuance():
    from evals.scoped import evaluate_scoped
    result=evaluate_scoped()
    assert result["A0"]["total_scripted_decisions"]==6
    assert result["A1"]["total_scripted_decisions"]==0
    assert result["A3_SCOPED"]["total_scripted_decisions"]==4
    assert result["A3_SCOPED"]["permit_uses"]==3


def test_permit_expires_during_release_hook(tmp_path):
    from agentguard.hooks import HookEngine, Hook, Event, Kind, Gate
    from agentguard.fixtures import fixture, AGENT, REVIEWER, GRANT
    from agentguard.contracts import Intent, State
    now = [1000]
    def advance(_):
        now[0] = 1002
        return Gate.PASS
    hooks = HookEngine((Hook("advance","1",Event.BEFORE_RESULT_RELEASE,Kind.GATE,advance),))
    g = fixture(tmp_path/"release-expiry.sqlite", mode="A3_SCOPED", hooks=hooks, clock=lambda: now[0])
    sid = g.admit(AGENT, GRANT)
    g.issue_read_permit(REVIEWER, sid, "orders", 1, 1)
    r = g.submit(AGENT, Intent(sid,"run","call","key","read",{"resource":"orders"}))
    assert g.execute(AGENT,r.request_id).state == State.SUCCEEDED
    assert g.get(AGENT,r.request_id).result is None


def test_review_scope_removed_during_claim(tmp_path):
    # Simulate a trusted host refreshing the in-memory reviewer directory.
    def refresh(_):
        gateway.reviewers = {}
        return Gate.PASS

    hooks = HookEngine((Hook("refresh", "1", Event.BEFORE_CLAIM, Kind.GATE, refresh),))
    gateway, sid, _ = setup(tmp_path, hooks)
    r = gateway.submit(AGENT, intent(sid, "one", "write", "report"))
    gateway.review(REVIEWER, r.request_id, r.plan_digest, True)
    result = gateway.execute(AGENT, r.request_id)
    assert (result.state, result.reason) == (State.STALE, "APPROVAL_INVALID")
    with gateway.store.tx() as c:
        assert c.execute("SELECT COUNT(*) FROM effects").fetchone()[0] == 0
        assert c.execute("SELECT content FROM resources WHERE id='report'").fetchone()[0] == "old"
