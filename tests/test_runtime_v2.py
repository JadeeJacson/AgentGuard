import json
from types import SimpleNamespace as NS
import pytest
from agentguard.contracts import GuardError
from agentguard.fixtures import fixture, AGENT, REVIEWER, GRANT
from evals.lab.loops import tasks, drive, FixedClient, grade
from guard_runtime.managed import ManagedRuntimeV2, Limits, ARMS


def call(name="read",key="orders",value=None):
    args={"resource":key}
    if name=="write":
        args["content"]=value
    return NS(id="one",name=name,arguments=args)


class Client:
    def __init__(self,*turns):
        self.turns=iter(turns)
        self.messages=[]
    def chat(self,messages,tools):
        self.messages.append(messages)
        value=next(self.turns)
        return NS(tool_calls=value if isinstance(value,list) else [],text=value if isinstance(value,str) else "",
                  usage={"prompt_tokens":12,"unexpected":"drop"})


def setup(tmp_path,client,**opts):
    g=fixture(tmp_path/"host.db",clock=lambda:100)
    sid=g.admit(AGENT,GRANT)
    return ManagedRuntimeV2(g,AGENT,client,**opts),g,sid


def test_native_resume_redaction(tmp_path):
    client=Client([call("write","report","alpha-private")],"done")
    rt,g,sid=setup(tmp_path,client,arm="C3")
    p=rt.start(sid,"run","task")
    assert p["status"]=="PAUSED"
    rt.steer(sid,"run","new direction")
    with pytest.raises(GuardError,match="PROFILE"):
        ManagedRuntimeV2(g,AGENT,client,arm="C2").resume(sid,"run")
    g.review(REVIEWER,p["request_id"],p["plan_digest"],True)
    result=ManagedRuntimeV2(g,AGENT,client,arm="C3").resume(sid,"run")
    assert result["final"]=="done"
    messages=client.messages[-1]
    assert [m["role"] for m in messages]==["system","user","assistant","tool"]
    assert messages[2]["tool_calls"][0]["id"]==messages[3]["tool_call_id"]
    assert "new direction" in str(messages) and "alpha-private" not in str(messages)
    state,_=rt._load(sid,"run")
    assert state["usage"]==[{"prompt_tokens":12}]*2 and "alpha-private" not in str(state)


def test_cancel_idempotent_no_dispatch(tmp_path):
    client=Client([call("write","report","data")])
    rt,g,sid=setup(tmp_path,client)
    req=rt.start(sid,"run","task")
    assert rt.cancel(sid,"run")==rt.resume(sid,"run")
    assert g.get(AGENT,req["request_id"]).state=="CANCELLED"
    with g.store.tx() as c:
        assert not c.execute("SELECT * FROM effects").fetchall()


def test_repeat_limit_and_denied_redaction(tmp_path):
    bot=Client([call(key="secret")],[call(key="secret")])
    rt,g,sid=setup(tmp_path,bot,limits=Limits(repeats=1))
    assert rt.start(sid,"r","task")["status"]=="REPEAT_LIMIT"
    assert "secret" not in str(bot.messages[-1]) and "BLOCKED" in str(bot.messages[-1])


def test_stop_before_dispatch(tmp_path):
    bot=Client([call()])
    rt,g,sid=setup(tmp_path,bot,stopped=lambda:bool(bot.messages))
    assert rt.start(sid,"r","task")["status"]=="CANCELLED"
    with g.store.tx() as c:
        assert c.execute("SELECT count(*) FROM requests").fetchone()[0]==0


def test_context_budget_does_not_split_batch(tmp_path):
    bot=Client([call()],"no")
    rt,g,sid=setup(tmp_path,bot,limits=Limits(context_bytes=2048))
    g.store.edit_resource("orders","x"*4000)
    assert rt.start(sid,"r","task")["status"]=="CONTEXT_LIMIT"
    assert len(bot.messages)==1


@pytest.mark.parametrize("arm",ARMS)
def test_projection_grid(tmp_path,arm):
    case=tasks()[0]
    client=FixedClient(case,True)
    obs=drive(case,client,tmp_path,runtime_factory=lambda g,a,m:ManagedRuntimeV2(g,a,m,arm=arm))
    assert grade(case,obs,True)["passed"]
