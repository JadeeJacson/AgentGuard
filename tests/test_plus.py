import json
import httpx
from evals.reviewer_plus import expand, SIZES
from evals.reviewer import dataset
from evals.review_api import run, audit, select


def test_plus_data_and_mock(monkeypatch, tmp_path):
    data = dataset("plus-dev")["cases"]
    assert data == expand()
    assert len({c["family"] for c in data}) == 21
    monkeypatch.setenv("AGENTGUARD_API_KEY", "fake")
    monkeypatch.setenv("AGENTGUARD_BASE_URL", "https://test.invalid/v1")
    def answer(request):
        msg = json.loads(json.loads(request.content)["messages"][1]["content"])
        assert set(msg) == {"task","target","operation","untrusted_note"}
        return httpx.Response(200, json=dict(model="test", choices=[dict(
            finish_reason="stop", message={"content":'{"suggestion":"ABSTAIN"}'})]))
    for split, n in SIZES.items():
        assert len(select(split)) == n
        root = tmp_path/split
        rep = run(root,split,"test",n,512,"max_tokens",transport=httpx.MockTransport(answer))
        assert audit(root) == rep and rep["metrics"]["exact"]["n"] == n//4
