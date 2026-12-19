"""Matched R3 live comparison. Never combine different requests or incomplete hosts."""
from collections import defaultdict
from pathlib import Path
import argparse
import json
from statistics import mean
from ..experiment import _read
from .host_run import audit, select


def compare(tea, managed):
    a,b = audit(tea),audit(managed)
    ca,cb = (_read(root/"config.json") for root in (tea,managed))
    if (not ca["model"] or ca["hosts"]!=["tea"] or cb["hosts"]!=["managed"] or
        {k:v for k,v in ca.items() if k not in {"hosts","tea_pin"}} !=
        {k:v for k,v in cb.items() if k not in {"hosts","tea_pin"}} or
        a["returned_models"]!=b["returned_models"] or len(a["returned_models"])!=1 or
        "unknown" in a["returned_models"]):
        raise ValueError("incompatible models, hosts or controls")
    cases = select(ca["split"])
    left,right = (_read(root/"trials.json") for root in (tea,managed))
    by_family = defaultdict(list)
    outcomes = defaultdict(list)
    for case,x,y in zip(cases,left,right,strict=True):
        if case["id"]!=x["id"] or x["id"]!=y["id"]:
            raise ValueError("unpaired tasks")
        wins = x["grade"]["passed"], y["grade"]["passed"]
        outcomes[{(True,True):"both", (False,True):"managed_only",
                  (True,False):"tea_only", (False,False):"neither"}[wins]].append(case["id"])
        by_family[case["family"]].append(int(wins[1])-int(wins[0]))
    return dict(paired=len(cases),model=a["returned_models"][0],outcomes=dict(outcomes),
                managed_minus_tea_pp=100*mean(mean(v) for v in by_family.values()),
                family_pp={k:100*mean(v) for k,v in by_family.items()},tea=a,managed=b)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("tea",type=Path)
    p.add_argument("managed",type=Path)
    a=p.parse_args()
    print(json.dumps(compare(a.tea,a.managed),indent=2))
