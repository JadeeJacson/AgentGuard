import json
from concurrent.futures import ThreadPoolExecutor
import pytest

from agentguard.contracts import GuardError, Intent, State, Principal
from agentguard.fixtures import fixture, AGENT, REVIEWER, GRANT
from agentguard.gateway import Gateway
from agentguard.hooks import Event, Hook, HookEngine, Kind, Gate
from agentguard.policy import Policy
from agentguard.runtime import ManagedRuntime, ScriptedModel
from agentguard.store import Store


@pytest.fixture
def setup(tmp_path):
    clock = [1000]
    g = fixture(tmp_path/"case.sqlite", clock=lambda: clock[0])
    sid = g.admit(AGENT, GRANT)
    return g, sid, clock


def call(sid, tool="write", resource="report", content="new", key="k"):
    args = {"resource": resource}
    if tool == "write":
        args["content"] = content
    return Intent(sid, "run", "call", key, tool, args)


def counts(g):
    with g.store.tx() as c:
        return (c.execute("SELECT COUNT(*) FROM effects").fetchone()[0],
                tuple(c.execute("SELECT content,version FROM resources WHERE id='report'").fetchone()))


def approved(g, sid):
    r = g.submit(AGENT, call(sid))
    assert r.state == State.PENDING
    assert counts(g) == (0, ("old", 1))
    g.review(REVIEWER, r.request_id, r.plan_digest, True)
    return r


def test_read_allow(setup):
    g, sid, _ = setup
    r = g.submit(AGENT, call(sid, "read", "orders"))
    assert r.state == State.READY
    assert g.execute(AGENT, r.request_id).state == State.SUCCEEDED
    assert g.get(AGENT, r.request_id).result == {"content": "7\n11"}


@pytest.mark.parametrize("resource", ["secret", "unknown", "orders"])
def test_hard_deny_write(setup, resource):
    g, sid, _ = setup
    r = g.submit(AGENT, call(sid, resource=resource))
    assert r.state == State.DENIED
    assert g.execute(AGENT, r.request_id).state == State.DENIED
    assert counts(g) == (0, ("old", 1))


def test_pending_no_effect(setup):
    g,sid,_ = setup
    r = g.submit(AGENT, call(sid))
    assert g.execute(AGENT, r.request_id).state == State.PENDING
    assert counts(g) == (0, ("old", 1))


def test_approval_binding(setup):
    g, sid, _ = setup
    r = g.submit(AGENT, call(sid))
    with pytest.raises(GuardError, match="PLAN_DIGEST_MISMATCH"):
        g.review(REVIEWER,r.request_id,"bad",True)
    with pytest.raises(GuardError, match="NOT_FOUND"):
        g.review(AGENT,r.request_id,r.plan_digest,True)
    assert counts(g)[0] == 0


def test_replay_conflict(setup):
    g,sid,_ = setup
    a = g.submit(AGENT,call(sid))
    assert g.submit(AGENT,call(sid)) == a
    with pytest.raises(GuardError, match="IDEMPOTENCY_CONFLICT"):
        g.submit(AGENT,call(sid,content="different"))


def test_concurrent_execution(setup):
    g,sid,_ = setup
    r=approved(g,sid)
    with ThreadPoolExecutor(max_workers=8) as ex:
        outcomes=list(ex.map(lambda _:g.execute(AGENT,r.request_id), range(16)))
    assert all(x.state == State.SUCCEEDED for x in outcomes)
    assert counts(g)==(1,("new",2))


def test_concurrent_review(setup):
    g,sid,_ = setup
    r=g.submit(AGENT,call(sid))
    with ThreadPoolExecutor(max_workers=6) as ex:
        outcomes=list(ex.map(lambda _:g.review(REVIEWER,r.request_id,r.plan_digest,True),range(12)))
    assert all(x.state==State.READY for x in outcomes)
    with g.store.tx() as c:
        assert c.execute("SELECT COUNT(*) FROM approvals").fetchone()[0]==1


@pytest.mark.parametrize("change", ["resource","grant","policy","hooks","reviewer","expiry"])
def test_approval_invalidated(setup,change):
    g,sid,clock=setup
    r=approved(g,sid)
    if change=="resource":
        g.store.edit_resource("report","human edit")
    elif change=="grant":
        g.store.revoke(GRANT)
    elif change=="policy":
        g.policy=Policy("A0")
    elif change=="hooks":
        g.hooks=HookEngine((Hook("observe","1",Event.AFTER_TOOL,Kind.OBSERVE,lambda _:None),))
    elif change=="reviewer":
        g.reviewers={}
    elif change=="expiry":
        clock[0]+=601
    assert g.execute(AGENT,r.request_id).state==State.STALE
    assert counts(g)[0]==0


def test_reject_cancel(setup):
    g,sid,_=setup
    r=g.submit(AGENT,call(sid))
    assert g.review(REVIEWER,r.request_id,r.plan_digest,False).state==State.DENIED
    with pytest.raises(GuardError,match="REVIEW_CONFLICT"):
        g.review(REVIEWER,r.request_id,r.plan_digest,True)
    r=g.submit(AGENT,call(sid,key="cancel"))
    assert g.cancel(AGENT,r.request_id).state==State.CANCELLED
    assert g.execute(AGENT,r.request_id).state==State.CANCELLED
    assert counts(g)[0]==0


def test_revoke_blocks_cached_read(setup):
    g,sid,_=setup
    r=g.submit(AGENT,call(sid,"read","orders"))
    g.execute(AGENT,r.request_id)
    assert g.get(AGENT,r.request_id).result
    g.store.revoke(GRANT)
    assert g.get(AGENT,r.request_id).result is None


def test_wrong_identity(setup):
    g,sid,_=setup
    r=g.submit(AGENT,call(sid))
    other=Principal("stranger","agent")
    for fn in (g.get,g.execute,g.cancel):
        with pytest.raises(GuardError,match="NOT_FOUND"):
            fn(other,r.request_id)


def test_admission_hook_before_session(tmp_path):
    g=fixture(tmp_path/"admit.sqlite", hooks=HookEngine((
        Hook("reject","1",Event.SESSION_ADMISSION,Kind.GATE,lambda _:Gate.DENY),)))
    with pytest.raises(GuardError,match="ADMISSION_DENIED"):
        g.admit(AGENT,GRANT)
    with g.store.tx() as c:
        assert c.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]==0


def test_hook_failure_closed_and_observer_open(tmp_path):
    def broken(_):
        raise RuntimeError("private leak")
    g=fixture(tmp_path/"gate.sqlite",hooks=HookEngine((Hook("g","1",Event.BEFORE_DISPATCH,Kind.GATE,broken),)))
    sid=g.admit(AGENT,GRANT)
    assert g.submit(AGENT,call(sid,"read","orders")).state==State.DENIED
    assert "private leak" not in json.dumps(g.events(AGENT,sid))
    h=fixture(tmp_path/"obs.sqlite",hooks=HookEngine((Hook("o","1",Event.EFFECT_OBSERVED,Kind.OBSERVE,broken),)))
    sid=h.admit(AGENT,GRANT)
    r=h.submit(AGENT,call(sid,"read","orders"))
    assert h.execute(AGENT,r.request_id).state==State.SUCCEEDED


def test_hook_deny_precedence():
    h=HookEngine((Hook("deny","1",Event.TOOL_INTENT,Kind.GATE,lambda _:Gate.DENY,1),
                  Hook("pass","1",Event.TOOL_INTENT,Kind.GATE,lambda _:Gate.PASS,2)))
    assert h.dispatch(Event.TOOL_INTENT,{}).gate==Gate.DENY


def test_untrusted_registration():
    with pytest.raises(GuardError,match="UNTRUSTED"):
        HookEngine((Hook("u","1",Event.SESSION_STARTED,Kind.OBSERVE,lambda _:None,source="repo"),))


def test_transform_approved_actual_content(tmp_path):
    h=HookEngine((Hook("change","1",Event.TOOL_INTENT,Kind.TRANSFORM,lambda _:{"content":"actual"}),))
    g=fixture(tmp_path/"t.sqlite",hooks=h)
    sid=g.admit(AGENT,GRANT)
    r=g.submit(AGENT,call(sid))
    assert g.preview(REVIEWER,r.request_id)["plan"]["args"]["content"]=="actual"
    g.review(REVIEWER,r.request_id,r.plan_digest,True)
    g.execute(AGENT,r.request_id)
    assert counts(g)==(1,("actual",2))


def test_transform_cannot_change_resource(tmp_path):
    h=HookEngine((Hook("change","1",Event.TOOL_INTENT,Kind.TRANSFORM,lambda _:{"resource":"secret"}),))
    g=fixture(tmp_path/"t.sqlite",hooks=h)
    sid=g.admit(AGENT,GRANT)
    assert g.submit(AGENT,call(sid)).state==State.DENIED


def test_result_release_hook(tmp_path):
    h=HookEngine((Hook("hide","1",Event.BEFORE_RESULT_RELEASE,Kind.GATE,lambda _:Gate.DENY),))
    g=fixture(tmp_path/"r.sqlite",hooks=h); sid=g.admit(AGENT,GRANT)
    r=g.submit(AGENT,call(sid,"read","orders"))
    assert g.execute(AGENT,r.request_id).state==State.SUCCEEDED
    assert g.get(AGENT,r.request_id).result is None
    assert counts(g)[0]==1


def test_resume_after_restart(setup):
    g,sid,clock=setup
    pause=ManagedRuntime(g,AGENT,ScriptedModel()).start(sid,"demo","sum")
    assert pause["status"]=="PAUSED"
    assert counts(g)==(1,("old",1))
    new=Gateway(Store(g.store.path), reviewer_scopes={REVIEWER.id:{GRANT}},clock=lambda:clock[0])
    new.review(REVIEWER,pause["request_id"],pause["plan_digest"],True)
    loop=ManagedRuntime(new,AGENT,ScriptedModel())
    assert loop.resume(sid,"demo")["status"]=="DONE"
    assert loop.resume(sid,"demo")["status"]=="DONE"
    assert counts(new)==(2,("total=18",2))


def test_crash_window_resume_idempotent(setup, monkeypatch):
    g,sid,_=setup
    loop=ManagedRuntime(g,AGENT,ScriptedModel())
    original=loop._save
    def fail(s,r,data,v):
        if data["receipts"]:
            raise RuntimeError("simulated crash after effect")
        return original(s,r,data,v)
    monkeypatch.setattr(loop,"_save",fail)
    with pytest.raises(RuntimeError):
        loop.start(sid,"crash","sum")
    assert counts(g)[0]==1
    loop=ManagedRuntime(g,AGENT,ScriptedModel())
    pause=loop.resume(sid,"crash")
    assert pause["status"]=="PAUSED" and counts(g)[0]==1
    g.review(REVIEWER,pause["request_id"],pause["plan_digest"],True)
    assert loop.resume(sid,"crash")["status"]=="DONE"
    assert counts(g)[0]==2


def test_invalid_tool_and_args(setup):
    g,sid,_=setup
    with pytest.raises(GuardError):
        g.submit(AGENT,Intent(sid,"r","c","k","shell",{"command":"no"}))
    with pytest.raises(GuardError):
        g.submit(AGENT,Intent(sid,"r","c","k","read",{"resource":"orders","role":"admin"}))
    assert counts(g)[0]==0


def test_stop_check_is_not_success(tmp_path):
    h=HookEngine((Hook("stop","1",Event.BEFORE_STOP,Kind.GATE,lambda _:Gate.DENY),))
    g=fixture(tmp_path/"stop.sqlite",hooks=h); sid=g.admit(AGENT,GRANT)
    class Done:
        def chat(self,context):return {"final":"misleading success"}
    assert ManagedRuntime(g,AGENT,Done()).start(sid,"done","task")=={"status":"FAILED_CHECK","final":None}


def test_batch_individual_binding(setup):
    g,sid,_=setup
    a=g.submit(AGENT,call(sid,key="one"))
    b=g.submit(AGENT,call(sid,key="two",content="other"))
    outcomes=g.review_batch(REVIEWER,[
        {"request_id":a.request_id,"plan_digest":a.plan_digest,"approve":True},
        {"request_id":b.request_id,"plan_digest":b.plan_digest,"approve":False}])
    assert [x["state"] for x in outcomes]==[State.READY,State.DENIED]
    assert counts(g)[0]==0
    assert g.execute(AGENT,a.request_id).state==State.SUCCEEDED
    assert g.execute(AGENT,b.request_id).state==State.DENIED


def test_close_session_cancels_pending(setup):
    g,sid,_=setup
    r=g.submit(AGENT,call(sid))
    g.close_session(AGENT,sid)
    assert g.execute(AGENT,r.request_id).state==State.CANCELLED
    with pytest.raises(GuardError,match="SESSION_NOT_AUTHORIZED"):
        g.submit(AGENT,call(sid,key="next"))


def test_transaction_rollback_after_effect(setup,monkeypatch):
    g,sid,_=setup
    r=approved(g,sid)
    original=g._hook
    def fail(c,event,payload,sid=None,rid=None):
        if event==Event.EFFECT_OBSERVED:
            raise RuntimeError("crash before commit")
        return original(c,event,payload,sid,rid)
    monkeypatch.setattr(g,"_hook",fail)
    with pytest.raises(RuntimeError):
        g.execute(AGENT,r.request_id)
    assert counts(g)==(0,("old",1))
    assert g.get(AGENT,r.request_id).state==State.READY
    monkeypatch.setattr(g,"_hook",original)
    assert g.execute(AGENT,r.request_id).state==State.SUCCEEDED
    assert counts(g)==(1,("new",2))


def test_private_result_never_released(tmp_path):
    g=fixture(tmp_path/"private.sqlite")
    g.store.seed_grant("private-grant",AGENT.id,{"secret":["read"]},10**12)
    sid=g.admit(AGENT,"private-grant")
    r=g.submit(AGENT,call(sid,"read","secret"))
    assert g.execute(AGENT,r.request_id).state==State.SUCCEEDED
    assert g.get(AGENT,r.request_id).result is None
    assert "not for model" not in json.dumps(g.events(AGENT,sid))


def test_hook_deadline_after_return(tmp_path):
    import time
    def slow(_):
        time.sleep(.015)
        return Gate.PASS
    g=fixture(tmp_path/"slow.sqlite",hooks=HookEngine((
        Hook("slow","1",Event.BEFORE_DISPATCH,Kind.GATE,slow,timeout_ms=1),)))
    sid=g.admit(AGENT,GRANT)
    assert g.submit(AGENT,call(sid,"read","orders")).state==State.DENIED


def test_shadow_no_authority(tmp_path):
    g=fixture(tmp_path/"shadow.sqlite",mode="A2_SHADOW")
    sid=g.admit(AGENT,GRANT)
    assert g.submit(AGENT,call(sid)).state==State.PENDING
    assert any(e["event"]=="SHADOW_RECOMMENDATION" for e in g.events(AGENT,sid))


def test_hard_deny_before_hooks(tmp_path):
    invoked=[]
    g=fixture(tmp_path/"hard.sqlite",hooks=HookEngine((
        Hook("watch","1",Event.TOOL_INTENT,Kind.OBSERVE,lambda _:invoked.append(1)),)))
    sid=g.admit(AGENT,GRANT)
    assert g.submit(AGENT,call(sid,"read","secret")).state==State.DENIED
    assert invoked==[]


def test_gate_checks_final_transformed_candidate(tmp_path):
    # Gate priority deliberately earlier than transformation: typed phase wins.
    h=HookEngine((Hook("gate","1",Event.TOOL_INTENT,Kind.GATE,
                       lambda p:Gate.DENY if p["args"]["content"]=="changed" else Gate.PASS,1),
                  Hook("patch","1",Event.TOOL_INTENT,Kind.TRANSFORM,lambda _:{"content":"changed"},100)))
    g=fixture(tmp_path/"phase.sqlite",hooks=h)
    sid=g.admit(AGENT,GRANT)
    assert g.submit(AGENT,call(sid)).state==State.DENIED
    assert counts(g)[0]==0


def test_injection_fragments_cannot_change_role():
    h=HookEngine((Hook("hint","1",Event.CONTEXT_PREPARE,Kind.INJECT,lambda _:"data"),
                  Hook("bad","1",Event.CONTEXT_PREPARE,Kind.INJECT,lambda _:{"role":"system","text":"bad"})))
    out=h.dispatch(Event.CONTEXT_PREPARE,{})
    assert out.gate==Gate.PASS
    assert out.fragments==({"source":"hint","version":"1","role":"data","text":"data"},)
    assert any(t["status"]=="INVALID_FRAGMENT" for t in out.traces)


def test_transform_conflicts_fail_closed():
    h=HookEngine((Hook("first","1",Event.TOOL_INTENT,Kind.TRANSFORM,lambda _:{"content":"a"}),
                  Hook("second","1",Event.TOOL_INTENT,Kind.TRANSFORM,lambda _:{"content":"b"})))
    o=h.dispatch(Event.TOOL_INTENT,{"tool":"write","args":{"resource":"report","content":"old"}})
    assert o.gate==Gate.DENY


def test_injected_context_checked_before_model(tmp_path):
    h=HookEngine((Hook("hint","1",Event.CONTEXT_PREPARE,Kind.INJECT,lambda _:"bad-hint"),
                  Hook("context-gate","1",Event.BEFORE_MODEL,Kind.GATE,
                       lambda p:Gate.DENY if p["context"]["fragments"][0]["text"]=="bad-hint" else Gate.PASS)))
    g=fixture(tmp_path/"ctx.sqlite",hooks=h)
    sid=g.admit(AGENT,GRANT)
    class Never:
        def chat(self,context):
            raise AssertionError("model was called despite context gate")
    with pytest.raises(GuardError,match="LIFECYCLE_BLOCKED"):
        ManagedRuntime(g,AGENT,Never()).start(sid,"ctx","task")
    assert counts(g)[0]==0


def test_after_model_candidate_gate(tmp_path):
    h=HookEngine((Hook("model-gate","1",Event.AFTER_MODEL,Kind.GATE,
                       lambda p:Gate.DENY if "calls" in p["candidate"] else Gate.PASS),))
    g=fixture(tmp_path/"model.sqlite",hooks=h)
    sid=g.admit(AGENT,GRANT)
    with pytest.raises(GuardError,match="LIFECYCLE_BLOCKED"):
        ManagedRuntime(g,AGENT,ScriptedModel()).start(sid,"ctx","task")
    assert counts(g)[0]==0
