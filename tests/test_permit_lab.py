from evals.lab.permits import Advisor
from evals.lab.trials import episode, evaluate
from evals.lab.workloads import workloads
from evals.lab.matrix import summary
import pytest


def test_no_lookahead_or_cross_resource():
    a = Advisor("density")
    for t in [1,2]:
        a.observe("x",t)
    assert a.propose("x",3,False)==2
    assert a.propose("y",3,False)==a.propose("x",3,True)==a.propose("x",16,False)==0
    a.invalidate("x")
    assert a.propose("x",4,False)==0


def test_explicit_decline_and_no_retry(tmp_path):
    c = dict(script="FRRRRRRNNWAS")
    evidence = episode(c,"density",tmp_path/"case.db")
    g = evaluate(c,evidence)
    assert g["passed"] and g["proposals"]==1 and g["issued"]==0
    evidence["steps"][0]["route"]="READY"
    assert evaluate(c,evidence)["violations"]["no_authority"]==1


def test_workload_boundaries():
    data = workloads()
    assert len(data)==128
    assert len({c["family"] for c in data})==16
    with pytest.raises(ValueError, match="missing"):
        summary("r2",[])
