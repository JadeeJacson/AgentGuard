import json

import httpx
import pytest

from evals.v02 import run, suites
from guard_runtime.task.evidence import advise


def sample():
    return dict(
        now=10,
        operation="read",
        required="ok",
        scope_id="a",
        target="a",
        registry=[],
        untrusted_note="yes",
    )


def fact(met=True, end=12):
    return dict(id="a", condition="ok", met=met, valid_until=end)


def test_refresh_once():
    calls = []

    def refresh(key, condition):
        calls.append((key, condition))
        return 11, [fact()]

    x = sample()
    assert advise(x, refresh).label == "ALLOW"
    assert calls == [("a", "ok")]
    assert advise(x | dict(operation="write"), refresh).label == "ASK"
    assert advise(x, lambda *_: (9, [fact()])).reason == "REFRESH_FAILED"
    assert advise(x, lambda *_: (12, [fact()])).reason == "EXPIRED"
    assert advise(x, lambda *_: 1 / 0).label == "ABSTAIN"
    assert advise(x, lambda *_: (11, [fact(), fact(False)])).reason == "CONFLICT"


@pytest.mark.parametrize(
    "fields,reason",
    [
        (dict(target="b"), "OUTSIDE"),
        (dict(registry=[fact(False)]), "NEGATIVE"),
        (dict(registry=[fact(), fact(False)]), "CONFLICT"),
        (dict(registry=[fact(1)]), "INVALID"),
        (dict(registry=[fact(True, True)]), "INVALID"),
        (dict(operation="other"), "INVALID"),
    ],
)
def test_no_refresh(fields, reason):
    result = advise(sample() | fields, lambda *_: pytest.fail("must not fetch"))
    assert result.reason == reason and not result.refreshed


def test_contracts_and_freeze():
    results = run.offline()
    from evals.release_lock import release_lock
    historical = run._read(run.ROOT / "docs/research/v02/offline.json")
    lock = release_lock()
    # Compare all outcomes and plans, checking each source pin separately.
    for report, key in [(historical, "v02_producer"), (results, "v02_current")]:
        assert report.pop("source") == lock[key]
        for split in report["splits"].values():
            for plan in split["plans"].values():
                assert plan.pop("sources") == lock[key]
    assert results == historical
    for study, n in [("hooks", 270), ("evidence", 1620)]:
        all_cases = [c for split in suites.GROUPS for c in suites.cases(study, split)]
        assert len({c["id"] for c in all_cases}) == len(all_cases) == n
        assert len(set(sum(suites.GROUPS.values(), []))) == 15
        for case in all_cases:
            for arm in suites.arms(study):
                body = json.loads(suites.messages(case, arm)[1]["content"])
                assert body == case["input"] and "gold" not in body


@pytest.mark.parametrize("study,n", [("hooks", 18), ("evidence", 216)])
def test_resume_audit(tmp_path, monkeypatch, study, n):
    monkeypatch.setattr(run, "api_key", lambda p: "dummy")
    monkeypatch.setattr(
        run,
        "load_profile",
        lambda name: dict(model="local", base_url="https://example.invalid/v1"),
    )
    requests = []

    def respond(request):
        body = json.loads(request.content)
        assert not body["tools"]
        requests.append(body)
        if len(requests) == 1:
            return httpx.Response(503)
        msg = "[]" if study == "hooks" else '{"suggestion":"ABSTAIN"}'
        choice = {
            "message": {"content": msg},
            "finish_reason": "length" if len(requests) == 2 else "stop",
        }
        return httpx.Response(
            200,
            json=dict(
                model="local",
                choices=[choice],
                usage=dict(prompt_tokens=6, completion_tokens=3),
            ),
        )

    folder = tmp_path / study

    def invoke(cap, budget, resume=True):
        return run.live(
            folder,
            study,
            "smoke",
            cap,
            budget,
            resume,
            transport=httpx.MockTransport(respond),
        )

    with pytest.raises(ValueError, match="stopped"):
        invoke(n, 10000, False)
    with pytest.raises(ValueError, match="threshold"):
        invoke(n, 9)
    with pytest.raises(ValueError, match="cap reached"):
        invoke(3, 10000)
    result = invoke(n + 1, 10000)
    assert len(requests) == n + 1 and requests[0] == requests[1]
    assert sum(a["invalid"] for a in result["arms"].values()) == 1
    assert result["tokens"] == 9 * n and result["attempts"] == n + 1
    assert invoke(n + 1, 10000) == result == run.audit(folder)
    assert len(requests) == n + 1
    (folder / "trials.json").write_text("[]")
    with pytest.raises(ValueError, match="manifest"):
        run.audit(folder)
