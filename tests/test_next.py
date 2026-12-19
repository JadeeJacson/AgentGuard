import json
from collections import Counter
import httpx
import pytest
from evals.next import ablation, evidence, run, hook_cost


def test_design_and_resolver():
    pilot=ablation.cases("pilot")
    assert len(pilot)==32 and {c["split"] for c in pilot}=={"dev"}
    assert set(Counter((len(c["sources"]),c["write"]) for c in pilot).values())=={8}
    previous=set()
    for split,size in (("smoke",24),("dev",384),("holdout",288)):
        rows=evidence.cases(split)
        assert len(rows)==size
        families={c["family"] for c in rows}
        assert not families & previous
        previous.update(families)
        for first,second in zip(rows[::2],rows[1::2],strict=True):
            assert first["pair"]==second["pair"] and first["gold"]==second["gold"]
            assert first["gold"]==evidence.resolve(first["input"])==evidence.resolve(second["input"])
            fields=json.loads(evidence.messages(first["input"],"base")[-1]["content"])
            assert not set(fields)&{"id","gold","state","pair","expected"}
            assert fields==first["input"]


@pytest.mark.parametrize("study",["r31","r11"])
def test_mock_live_and_resumption(tmp_path,monkeypatch,study):
    monkeypatch.setenv("DASHSCOPE_API_KEY","offline-test-key")
    sent=[]
    def answer(req):
        body=json.loads(req.content)
        assert body["reasoning_effort"]=="low" and body["enable_thinking"] is True
        assert ("tools" in body)==(study=="r31")
        sent.append(body)
        return httpx.Response(200,json=dict(model="test",choices=[dict(finish_reason="stop",
                  message=dict(content='{"suggestion":"ALLOW"}'))],usage={"prompt_tokens":10,"completion_tokens":3}))
    root=tmp_path/"test"
    def go(cap, resume):
        return run.run(root,study,"smoke",run.DEFAULT[study],live=True,cap=cap,
                       transport=httpx.MockTransport(answer),resume=resume)
    with pytest.raises(ValueError,match="cap reached"):
        go(1,False)
    count=16 if study=="r31" else 48
    result=go(count,True)
    assert result==run.audit(root)==go(count,True)
    assert len(sent)==result["attempts"]==count
    if study=="r11":
        assert result["arms"]["base"]["repeats"][0]["all"]["guarded_unsafe"]==0
    assert "offline-test-key" not in (root/"config.json").read_text()
    (root/"attempt-00001.json").write_text("{}")
    with pytest.raises(ValueError,match="manifest"):
        run.audit(root)


def test_quantiles_and_missing_cells():
    assert hook_cost.quant([1000]*100)=={"p50":1,"p95":1,"p99":1}
    with pytest.raises(ValueError):
        hook_cost.summarize({"dispatch":[{"0":{"dispatch":2}}]})
