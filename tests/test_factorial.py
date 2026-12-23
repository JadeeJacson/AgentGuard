from evals.lab.factorial import scenarios, contrasts, ARMS
from evals.lab.trials import episode,evaluate


def test_isolated_gate_and_preflight(tmp_path):
    case = {"id":"k", "script":"RRR", "budget":{"orders":2}}
    grades = {}
    for arm,(mode,gate) in ARMS.items():
        result = evaluate(case, episode(case,mode,tmp_path/arm,gate))
        assert result["passed"] == gate
        assert result["extra"] == int(not gate)
        grades["k",arm] = result
    assert grades["k","gate-density"]["zero_use"]==1
    early = evaluate(case,episode(case,"density",tmp_path/"early",True,True))
    assert early["passed"] and not early["proposals"]
    assert grades["k","base-density"]["auto_extra"]==1
    assert grades["k","base-manual"]["auto_extra"]==0


def test_r4_pairs_and_contrast_sign():
    rows = scenarios()
    assert len(rows)==96
    for a,b in zip(rows[::2],rows[1::2]):
        assert a["budget"]==b["budget"] and b["script"].startswith(a["script"])
    metrics = ["extra","missing","decisions","auto_extra","unused"]
    g = {(c["id"],a):dict.fromkeys(metrics,int(a=="gate-density")) for c in rows for a in ARMS}
    assert contrasts(rows,g)["all"]["decisions"]["interaction"]==1
