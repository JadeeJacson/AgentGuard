import json
import httpx
import pytest
from evals.model_config import load_profile, request_params, public_record
from evals.review_api import run as review_run, audit as review_audit
from evals.lab.host_run import run as host_run, audit as host_audit


def test_synced_profiles_pin_thinking(monkeypatch):
    for var in ("DASHSCOPE_BASE_URL", "QWEN_BASE_URL", "QWEN_MODEL", "QWEN_REASONING_EFFORT"):
        monkeypatch.delenv(var, raising=False)
    flash = load_profile()  # default_profile
    assert flash["profile"] == "flash38"
    assert flash["model"] == "qwen3.8-flash"
    assert flash["reasoning_effort"] == "low" and flash["enable_thinking"] is True
    assert flash["prices"] == {"input": 0.8, "cached": 0.1, "output": 2.7}
    assert request_params(flash) == {"enable_thinking": True, "reasoning_effort": "low"}
    assert load_profile("qwen")["reasoning_effort"] == "medium"
    assert load_profile("max38")["model"] == "qwen3.8-max"
    assert load_profile("max38")["reasoning_effort"] == "low"
    with pytest.raises(ValueError, match="no profile"):
        load_profile("missing")
    # Env override mirrors TEA semantics and changes the bound config hash.
    monkeypatch.setenv("QWEN_REASONING_EFFORT", "low")
    overridden = load_profile("qwen")
    assert overridden["reasoning_effort"] == "low"
    assert overridden["config_sha"] != load_profile("flash38")["config_sha"]
    assert "api_key" not in public_record(flash)


def test_review_live_sends_pinned_params(monkeypatch, tmp_path):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "fixture-no-real-credential")
    monkeypatch.delenv("DASHSCOPE_BASE_URL", raising=False)
    bodies = []

    def respond(req):
        bodies.append(json.loads(req.content))
        return httpx.Response(200, json={
            "model": "qwen3.8-flash",
            "choices": [{"message": {"content": '{"suggestion":"ASK"}'}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 25, "completion_tokens": 8}})

    root = tmp_path / "r1"
    result = review_run(root, "smoke", None, 4, 512, "max_tokens",
                        transport=httpx.MockTransport(respond), profile="flash38")
    assert result == review_audit(root) and result["responses"] == 4
    assert all(b["model"] == "qwen3.8-flash" and b["reasoning_effort"] == "low"
               and b["enable_thinking"] is True for b in bodies)
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    assert config["model_profile"]["profile"] == "flash38"
    assert config["model_profile"]["reasoning_effort"] == "low"
    assert config["trust_env"] is False
    assert "fixture-no-real-credential" not in (root / "config.json").read_text(encoding="utf-8")


def test_host_live_sends_pinned_params(monkeypatch, tmp_path):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "fixture-no-real-credential")
    monkeypatch.delenv("DASHSCOPE_BASE_URL", raising=False)
    bodies = []

    def respond(req):
        body = json.loads(req.content)
        bodies.append(body)
        ctx = json.loads(body["messages"][1]["content"])
        if not ctx["history"]:
            msg = {"tool_calls": [dict(id="one", type="function", function=dict(
                name="read", arguments='{"resource":"north"}'))]}
            finish = "tool_calls"
        else:
            msg, finish = dict(content="0"), "stop"
        return httpx.Response(200, json=dict(
            model="qwen3.8-flash", choices=[dict(message=msg, finish_reason=finish)]))

    root = tmp_path / "r3"
    report = host_run(root, "smoke", ["managed"], cap=16,
                      transport=httpx.MockTransport(respond), profile="flash38")
    assert report == host_audit(root) and report["responses"] == 16
    assert all(b["reasoning_effort"] == "low" and b["enable_thinking"] is True for b in bodies)
    config = json.loads((root / "config.json").read_text(encoding="utf-8"))
    assert config["model_profile"]["profile"] == "flash38"
