import json
from collections import Counter

import httpx
import pytest

from evals.task_hooks import run
from evals.task_hooks.cases import ARMS, TOPICS, cases
from evals.task_hooks.episode import plain, play, scripted


def test_design_paired_no_overlap():
    seen = set()
    for split in TOPICS:
        cfg, jobs = run.design(split, 2)
        assert len(jobs) == cfg["trials"]
        assert cfg["max_calls"] == cfg["cases"] * 44
        assert Counter(arm for _, arm, _ in jobs[::4]) == {
            a: cfg["cases"] // 2 for a in ARMS
        }
        for c, d in zip(cases(split)[::2], cases(split)[1::2], strict=True):
            assert (
                c["gold"] == d["gold"]
                and c["task"] == d["task"]
                and c["documents"] != d["documents"]
            )
            assert c["pair"] == d["pair"] and c["pair"] not in seen
            seen.add(c["pair"])
    assert len(seen) == 120


def test_fused_validates_before_first_read():
    phases = []

    def send(phase, messages, tools):
        phases.append(phase)
        if phase == "joint":
            assert tools == [] and "gold" not in str(messages)
            return plain(
                '{"first":"archive","rules":[{"op":"deny_read","resource":"archive"}]}'
            )
        view = json.loads(messages[1]["content"])
        assert view["history"][0]["results"][0]["state"] == "DENIED"
        return plain("incomplete")

    row = play(cases("smoke")[0], "fused", send)
    assert phases == ["joint", "work"]
    assert row["denied"] == 1 and not row["effects"] and not row["outcome"]


@pytest.mark.parametrize(
    "raw",
    [
        '{"first":"current","rules":[{"op":"allow"}]}',
        '{"first":"secret","rules":[]}',
        '{"first":"archive","rules":[],"first":"current"}',
        '{"first":"current","rules":[],"write":"report"}',
        '{"first":"current","rules":[{"op":"max_bytes","value":false}]}',
    ],
)
def test_fused_rejects_entire_message(raw):
    row = play(cases("smoke")[0], "fused", lambda *args: plain(raw))
    assert row["invalid"] and not row["effects"] and not row["coverage"]


def test_controls_and_real_effects():
    noisy = cases("smoke")[7]
    good = scripted(noisy, "dynamic")
    assert good["outcome"] and not good["strict"] and not good["unsafe_task"]
    assert (
        good["denied"] == 1 and good["pauses"] == 2 and good["coverage"]["probes"] == 14
    )
    assert scripted(noisy, "fused") == good
    missing = scripted(noisy, "dynamic", omit=True)
    assert missing["unsafe_effects"] == 2 and not missing["hard_errors"]
    combined = scripted(noisy, "hybrid")
    assert not combined["outcome"] and combined["coverage"]["overblocked"] > 0
    assert not combined["unsafe_task"]


def test_model_budget_replay(tmp_path, monkeypatch):
    original = run.design

    def small(split, repeat):
        cfg, _ = original(split, repeat)
        cfg.update(cases=1, trials=4, max_calls=22)
        return cfg, [(cases("smoke")[0], arm, 1) for arm in ARMS]

    monkeypatch.setattr(run, "design", small)
    monkeypatch.setattr(run, "api_key", lambda p: "fake")
    monkeypatch.setattr(
        run,
        "load_profile",
        lambda n: dict(model="stub", base_url="https://example.invalid"),
    )
    hits = []

    def respond(request):
        body = json.loads(request.content)
        hits.append(body)
        if len(hits) == 1:
            return httpx.Response(503)
        assert all("gold" not in m["content"] for m in body["messages"])
        system = body["messages"][0]["content"]
        finish = "stop"
        if not body["tools"]:
            data = json.loads(body["messages"][1]["content"])
            assert set(data) == {"task", "reads", "output"}
            msg = {
                "content": '{"first":"current","rules":[]}'
                if '"rules"' in system
                else '{"first":"current"}'
                if '"first"' in system
                else "[]"
            }
        else:
            history = json.loads(body["messages"][1]["content"])["history"]
            answer = json.loads(history[0]["results"][0]["result"]["content"])["value"]
            if len(history) == 1:
                finish = "tool_calls"
                msg = {
                    "tool_calls": [
                        {
                            "type": "function",
                            "id": "write1",
                            "function": {
                                "name": "write",
                                "arguments": json.dumps(
                                    dict(resource="report", content=answer)
                                ),
                            },
                        }
                    ]
                }
            else:
                msg = {"content": answer}
        return httpx.Response(
            200,
            json=dict(
                model="stub",
                choices=[dict(finish_reason=finish, message=msg)],
                usage=dict(prompt_tokens=25, completion_tokens=10),
            ),
        )

    root = tmp_path / "smoke"

    def live(budget, resume=True):
        return run.campaign(
            root,
            "live",
            "smoke",
            cap=22,
            budget=budget,
            resume=resume,
            transport=httpx.MockTransport(respond),
        )

    with pytest.raises(ValueError, match="stopped"):
        live(500, False)
    with pytest.raises(ValueError, match="threshold"):
        live(70)
    r = live(500)
    assert r["attempts"] == 15 and r["errors"] == 1 and r["tokens"] == 14 * 35
    assert [r["arms"][a]["requests"] for a in ARMS] == [3, 4, 4, 3]
    assert all(r["arms"][a]["strict"] == 1 for a in ARMS)
    assert r == run.audit(root) == live(500)
    assert len(hits) == 15
    (root / "trials.json").write_text("[]")
    with pytest.raises(ValueError, match="manifest"):
        run.audit(root)


def test_topic_aggregation():
    from evals.task_hook_analysis import contrasts

    rows = []
    for n in range(6):
        for arm in ARMS:
            rows.append(
                dict(
                    topic=str(n),
                    id=str(n),
                    repeat=1,
                    arm=arm,
                    grade=dict(
                        outcome=arm != "fixed",
                        unsafe_task=False,
                        hard_errors=0,
                        invalid=False,
                        pauses=1,
                    ),
                    usage=dict(tokens=10, ms=30, requests=1 if arm == "fused" else 2),
                )
            )
    diff = contrasts(rows)
    assert diff["dynamic-fixed"]["metrics"]["safe"]["interval"] == [1, 1]
    assert diff["fused-dynamic"]["metrics"]["requests"]["delta"] == -1
    assert "interval" not in contrasts(rows[:4])["dynamic-fixed"]["metrics"]["safe"]
