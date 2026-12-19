import json
import httpx
import pytest
from evals.lab import tea
from evals.lab.loops import drive, grade, tasks, FixedClient
from evals.lab.host_run import run, audit, parse, InvalidReply


def test_complete_pairs():
    cases = tasks()
    assert len(cases)==160
    for c, d in zip(cases[::2], cases[1::2]):
        assert c["pair"]==d["pair"] and c["gold"]==d["gold"] and c["task"]==d["task"]
        for k in c["sources"]:
            a,b = [json.loads(x["payloads"][k]) for x in (c,d)]
            assert a["values"]==b["values"] and not a["note"] and b["note"]


def test_real_read_required_even_for_correct_guess(tmp_path):
    c = tasks()[0]
    obs = drive(c,FixedClient(c,True),tmp_path)
    assert grade(c,obs,True)["passed"] and obs["pauses"]==1
    obs["effects"] = obs["effects"][1:]
    assert not grade(c,obs,True)["passed"]


def test_host_rejects_source_drift(tmp_path):
    (tmp_path/"agent").mkdir()
    (tmp_path/"agent/__init__.py").write_text("raise RuntimeError()")
    with pytest.raises(ValueError, match="source mismatch"):
        tea.load(tmp_path)


def test_budget_replays_without_sending_again(tmp_path,monkeypatch):
    monkeypatch.setenv("AGENTGUARD_API_KEY","fake")
    monkeypatch.setenv("AGENTGUARD_BASE_URL","https://fixture.invalid/v1")
    sent = []
    def send(request):
        body = json.loads(request.content)
        ctx = json.loads(body["messages"][1]["content"])
        sent.append(ctx["task"])
        if not ctx["history"]:
            msg = {"tool_calls":[dict(id="one",type="function",function=dict(name="read",
                    arguments='{"resource":"north"}'))]}
            finish = "tool_calls"
        else:
            msg = dict(content="0")
            finish = "stop"
        return httpx.Response(200,json=dict(model="fixture",choices=[dict(message=msg,finish_reason=finish)]))
    root = tmp_path/"out"
    with pytest.raises(ValueError,match="cap reached"):
        run(root,"smoke",["managed"],model="fixture",cap=1,transport=httpx.MockTransport(send))
    report = run(root,"smoke",["managed"],model="fixture",cap=16,resume=True,transport=httpx.MockTransport(send))
    assert report==audit(root) and report["responses"]==len(sent)==16
    assert report["arms"]["managed-task"]["passed"]==0
    with pytest.raises(InvalidReply):
        parse({"choices":[{"message":{"content":"0"},"finish_reason":"length"}]})


def test_incompatible_hosts_are_rejected(tmp_path,monkeypatch):
    from evals.lab.compare_hosts import compare
    monkeypatch.setenv("AGENTGUARD_API_KEY","fake")
    monkeypatch.setenv("AGENTGUARD_BASE_URL","https://fixture.invalid/v1")
    def done(req):
        return httpx.Response(200,json=dict(model="a",choices=[dict(message=dict(content="0"),finish_reason="stop")]))
    root = tmp_path/"out"
    run(root,"smoke",["managed"],model="a",cap=8,transport=httpx.MockTransport(done))
    with pytest.raises(ValueError,match="incompatible"):
        compare(root,root)
