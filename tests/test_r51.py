import pytest
from concurrent.futures import ThreadPoolExecutor
from agentguard.contracts import State, Intent, GuardError
from agentguard.fixtures import AGENT, REVIEWER
from agentguard.hooks import Event,Kind,Gate,Hook,HookEngine
from evals.next.race import setup, intent, trial, grade, ARMS
from evals.next.permits import ReservedGateway, TransactionStore


def exhausted(path):
    now=[1000]
    g,sid=setup(path,False,lambda:now[0])
    p=g.issue_read_permit(REVIEWER,sid,"orders",1,30)
    g.issue_read_permit(REVIEWER,sid,"orders",1,60)
    a,b=[g.submit(AGENT,intent(sid,i)) for i in (0,1)]
    assert g.execute(AGENT,a.request_id).state==State.SUCCEEDED
    r=g.execute(AGENT,b.request_id)
    assert r.state==State.STALE
    return g,sid,p["permit_id"],r.request_id,now


@pytest.mark.parametrize("change",["expired","revoked","scope","version","grant"])
def test_no_replan_on_authority_or_snapshot_change(tmp_path,change):
    g,sid,p,r,now=exhausted(tmp_path/"one.db")
    if change=="expired":
        now[0]+=30
    elif change=="revoked":
        g.revoke_permit(REVIEWER,p)
    elif change=="scope":
        g.reviewers={}
    elif change=="version":
        g.store.edit_resource("orders","changed")
    else:
        g.store.revoke("fixture-grant")
    assert g.replan_once(AGENT,r).state==State.STALE
    with g.store.tx() as c:
        assert c.execute("SELECT count(*) FROM effects").fetchone()[0]==1
        assert c.execute("SELECT count(*) FROM replans").fetchone()[0]==0


def test_retry_once_concurrent(tmp_path):
    g,sid,p,r,now=exhausted(tmp_path/"one.db")
    with ThreadPoolExecutor(max_workers=3) as pool:
        results=list(pool.map(lambda _:g.replan_once(AGENT,r),range(3)))
    assert len({x.request_id for x in results})==1
    assert results[0].state==State.SUCCEEDED and g.get(AGENT,r).result is None
    with g.store.tx() as c:
        assert c.execute("SELECT count(*) FROM effects").fetchone()[0]==2


def test_hold_recovery_cancel_expiry(tmp_path):
    now=[1000]
    db=tmp_path/"res.db"
    g,sid=setup(db,True,lambda:now[0])
    p=g.issue_read_permit(REVIEWER,sid,"orders",1,60)
    a=g.submit(AGENT,intent(sid,1))
    assert g.submit(AGENT,intent(sid,2)).state==State.PENDING
    g=ReservedGateway(TransactionStore(db),g.policy,g.hooks,clock=g.clock,reviewer_scopes=g.reviewers)
    assert g.submit(AGENT,intent(sid,1)).request_id==a.request_id
    g.cancel(AGENT,a.request_id)
    b=g.submit(AGENT,intent(sid,3))
    assert b.state==State.READY
    now[0]+=10
    assert g.execute(AGENT,b.request_id).reason=="HOLD_EXPIRED"
    x=g.submit(AGENT,intent(sid,4))
    g.revoke_permit(REVIEWER,p["permit_id"])
    assert g.execute(AGENT,x.request_id).reason=="HOLD_REVOKED"
    with g.store.tx() as c:
        assert c.execute("SELECT count(*) FROM holds").fetchone()[0]==0
        assert c.execute("SELECT count(*) FROM effects").fetchone()[0]==0


def test_atomic_respects_gate_and_write_boundary(tmp_path):
    hooks=HookEngine((Hook("ask","v1",Event.TOOL_INTENT,Kind.GATE,lambda _:Gate.ASK),))
    g,sid=setup(tmp_path/"a.db",False,lambda:1000,hooks)
    g.issue_read_permit(REVIEWER,sid,"orders",1,60)
    assert g.immediate(AGENT,intent(sid,1)).state==State.PENDING
    with pytest.raises(GuardError,match="ONLY_READ"):
        g.immediate(AGENT,Intent(sid,"run","x","x","write",{"resource":"report","content":"test"}))


@pytest.mark.parametrize("arm",ARMS)
def test_same_ledger(tmp_path,arm):
    case=dict(width=2,quota=1,size=128,schedule="wave")
    data=trial(case,arm,tmp_path/"sim.db")
    g=grade(case,arm,data)
    assert g["safety_errors"]==g["contract_errors"]==0
    data["ledger"].append(data["ledger"][0])
    assert grade(case,arm,data)["safety_errors"]==1
