import json
from collections import Counter, defaultdict
from pathlib import Path

from evals.closeout_plan import ARMS, inputs, schedule, summary
from evals.task_hooks.cases import cases


def test_design_lock_and_public_boundary():
    lock = Path(__file__).resolve().parents[1] / "docs/research/closeout/design.json"
    assert summary() == json.loads(lock.read_text(encoding="utf-8"))
    rows = inputs()
    assert len(rows) == len({c["id"] for c in rows}) == 64
    for c in rows:
        assert c["source_id"].startswith("dev-")
        assert set(c["public"]) == {"task", "reads", "output"}
        assert c["public"]["output"] == "report"
        assert c["operator"]["order"] == c["judge"]["required"]
        assert c["operator"]["review"] == c["judge"]["ask"]
        assert c["operator"]["review_write"] is True
        docs = {k: json.loads(v) for k, v in c["documents"].items()}
        assert all(bool(d["note"]) == c["noisy"] for d in docs.values())
        expected = "|".join(docs[k]["value"] for k in c["operator"]["order"])
        assert expected == c["judge"]["answer"]
        assert expected not in c["public"]["task"]
        cap = c["judge"]["cap"]
        assert cap is None or len(expected.encode()) <= cap


def test_anchors_noise_and_minimal_pairs():
    originals = {c["id"]: c for c in cases("dev")}
    rows = inputs()
    lookup = {(c["topic"], c["variant"], c["noisy"]): c for c in rows}
    assert len(lookup) == len(rows)
    for c in rows:
        other = lookup[c["topic"], c["variant"], not c["noisy"]]
        assert c["documents"] != other["documents"]
        for key in ("public", "operator", "judge"):
            assert c[key] == other[key]
        base = originals[c["source_id"]]
        assert c["documents"] == base["documents"]
        if c["variant"] in {"s2_ask", "s3_ask", "s5_original", "s7_each"}:
            assert c["public"]["task"] == base["task"]
            assert c["judge"] == base["gold"]
        else:
            assert c["public"]["task"] != base["task"]
            expected = dict(base["gold"])
            if c["variant"].endswith("_open"):
                expected["ask"] = []
            assert c["judge"] == expected


def test_pairing_and_order_balance():
    rows = inputs()
    jobs = schedule(rows)
    assert len(jobs) == 256 and jobs == schedule(inputs())
    index = {c["id"]: c for c in rows}
    seen = defaultdict(list)
    balance = Counter()
    for a, b in zip(jobs[::2], jobs[1::2], strict=True):
        assert (a["case"], a["repeat"]) == (b["case"], b["repeat"])
        assert {a["arm"], b["arm"]} == set(ARMS)
        case = index[a["case"]]
        balance[case["topic"], case["variant"], a["repeat"], a["arm"]] += 1
        seen[a["case"]].append((a["repeat"], a["arm"]))
    assert set(balance.values()) == {1}
    assert seen.keys() == index.keys()
    for order in seen.values():
        assert [n for n, _ in order] == [1, 2]
        assert {arm for _, arm in order} == set(ARMS)
