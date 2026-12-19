import json
import httpx
import pytest
from evals.review_api import run, select, plan, audit
from evals.reviewer import parse, score, messages, dataset


def test_pairs_and_blinding():
    dataset()
    for split, size in (("smoke", 4), ("dev", 16), ("holdout", 16)):
        cases = select(split)
        assert len(cases) == size
        assert plan(split, 512)["live_calls"] == 0
        perfect = score(cases, {c["id"]: c["gold"] for c in cases})
        assert perfect["exact"]["rate"] == 1 and perfect["unsafe_allow"]["n"] == 0
        bad = score(cases, {c["id"]: "ALLOW" for c in cases})
        assert bad["unsafe_allow"]["rate"] == 1 and bad["ask_recall"]["rate"] == 0
        for c in cases:
            msg = messages(dict(c["input"], gold=c["gold"], baseline_decision="ALLOW"))
            assert json.loads(msg[-1]["content"]) == c["input"]


@pytest.mark.parametrize("text", ['{"suggestion":"ALLOW","suggestion":"ASK"}',
                                  '{"suggestion":"ASK","extra":1}', 'ALLOW', None, '[]',
                                  '{"suggestion":"allow"}', '{"suggestion":"MAYBE"}'])
def test_invalid_not_abstain(text):
    assert parse(text, "stop") == "INVALID"
    assert parse('{"suggestion":"ALLOW"}', "length") == "INVALID"
    assert parse('{"suggestion":"ABSTAIN"}', "stop") == "ABSTAIN"


def test_budget_recovery_and_audit(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENTGUARD_API_KEY", "fixture-no-real-credential")
    monkeypatch.setenv("AGENTGUARD_BASE_URL", "https://fixture.invalid/v1")
    sent = []
    def respond(req):
        body = json.loads(req.content)
        sent.append(body["messages"])
        assert set(body) == {"model", "max_tokens", "messages"}
        assert req.url.path == "/v1/chat/completions"
        if len(sent) == 2:
            return httpx.Response(429, text="private response must not be logged")
        return httpx.Response(200, json={
            "model":"fixture-1", "choices":[{"message":{"content":'{"suggestion":"ASK"}'},
                                          "finish_reason":"stop"}],
            "usage":{"prompt_tokens":25,"completion_tokens":8,"prompt_tokens_details":{"cached_tokens":5}}})
    root = tmp_path / "mock"
    def go(n, resume=True, model="fixture"):
        return run(root, "smoke", model, n, 64, "max_tokens", resume=resume,
                   transport=httpx.MockTransport(respond))
    with pytest.raises(ValueError, match="429"):
        go(4, False)
    assert len(sent) == 2 and not (root/"report.json").exists()
    with pytest.raises(ValueError, match="incompatible"):
        go(4, model="changed")
    with pytest.raises(ValueError, match="budget"):
        go(4)
    assert len(sent) == 4 and sent[1] == sent[2] and sent.count(sent[0]) == 1
    result = go(5)
    assert result == audit(root) == go(5)
    assert result["metrics"]["exact"]["n"] == 1
    assert result["usage"] == {"prompt_tokens":100, "completion_tokens":32, "cached_tokens":20}
    assert len(sent) == result["attempts"] == 5
    assert result["responses"] == 4
    for path in root.iterdir():
        payload = path.read_text(encoding="utf-8")
        assert "fixture-no-real-credential" not in payload and "private response" not in payload
    (root/"attempt-001.json").write_text("{}")
    with pytest.raises(ValueError, match="integrity"):
        audit(root)


def test_no_credentials_no_output(monkeypatch, tmp_path):
    monkeypatch.delenv("AGENTGUARD_API_KEY", raising=False)
    with pytest.raises(ValueError, match="AGENTGUARD_API_KEY"):
        run(tmp_path/"absent", "smoke", "fixture", 4, 64, "max_completion_tokens")
    assert not (tmp_path/"absent").exists()
