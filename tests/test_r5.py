from collections import Counter
import pytest
from evals.lab.human import CONDITIONS, collect, grade, report, schedule, show, simulate
from evals.lab.performance import bench, metrics, percentiles


def test_counterbalance_and_blind_display():
    order = Counter()
    for slot in range(16):
        groups = schedule(slot)
        assert {g["condition"] for g in groups} == set(CONDITIONS)
        assert sum(len(p) for g in groups for p in g["pages"]) == 48
        for pos,g in enumerate(groups):
            order[g["condition"],pos] += 1
            items = [r for page in g["pages"] for r in page]
            assert sorted(r["mismatch"] for r in items if r["required"]=="n")==[0,1,2,3]
            assert all((r["task"]==r["proposal"])==(r["required"]=="y") for r in items)
            assert "required" not in show(g["pages"][0])
    assert set(order.values())=={4}


def test_withdrawal_and_clock():
    def trial(last):
        seq = ["同意"]
        for g in schedule(1):
            seq.append("")
            seq += ["".join(x["required"] for x in p) for p in g["pages"]]
        seq.append(last)
        return collect(1,lambda _:seq.pop(0),lambda _:None, iter(range(100)).__next__)
    assert trial("q") is None
    scores = grade(trial("保存"))
    assert all(c["erroneous_approval"]==0 and c["elapsed_ms"]==1000*c["pages"] for c in scores.values())


def test_exclude_idle_keep_mistakes_and_reject_mixing():
    x = simulate(0,3)
    x["pages"][0]["ms"]=61000
    assert grade(x)["single-low"]["timed_items"]==7
    with pytest.raises(ValueError,match="duplicate"):
        report([x,x],"simulation")
    with pytest.raises(ValueError,match="source"):
        report([x],"human")
    x["pages"].pop()
    with pytest.raises(ValueError,match="incomplete"):
        grade(x)


def test_real_performance_accounting(tmp_path):
    data = bench(tmp_path/"perf.db","scoped",128,2,4,warmup=1)
    assert metrics(data)["ok"] and data["facts"]["usages"]==5
    data["facts"]["effects"]=0
    assert not metrics(data)["ok"]
    assert percentiles([1_000_000]*19)==dict(p50=1,p95=None,p99=None)


def test_two_valid_permits_single_frozen_binding():
    from evals.lab.contention import run
    result = run(4,1)
    assert result["first"]==1 and result["spare"]==result["stale"]==3
    assert result["stale_effects"]==0 and result["used"]==4
