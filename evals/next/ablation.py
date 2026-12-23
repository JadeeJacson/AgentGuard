"""R3.1 matched contexts. Keep original route scoring and report all dimensions."""
from tempfile import TemporaryDirectory
from pathlib import Path
from collections import Counter
from guard_runtime.managed import ManagedRuntimeV2, ARMS
from ..lab.loops import drive, grade, tasks, FixedClient
from ..lab import tea
from ..provenance import fingerprint

# 16 paired inputs chosen by topic, payload size, number of sources and output mode.
# One from all twelve development families and one additional pair from four.
PILOT = ("t01-0","t02-0","t03-1","t04-1","t05-2","t06-2","t07-3","t08-3",
         "x0-0","x1-0","x2-1","x3-1","t01-2","t02-2","t03-3","t04-3")


def cases(split):
    if split=="pilot":
        # pair names use the size index, not the original task suffix.
        return [r for r in tasks() if r["pair"] in PILOT]
    if split not in ("smoke","dev","challenge","all"):
        raise ValueError("split")
    return [r for r in tasks() if split=="all" or r["split"]==split]


class Meter:
    def __init__(self,client):
        self.client=client
        self.log=[]
    def chat(self,messages,tools):
        row=dict(request=fingerprint([messages,tools]),calls=[])
        self.log.append(row)
        reply=self.client.chat(messages,tools)
        row["calls"]=[[x.name,x.arguments.get("resource")] for x in reply.tool_calls]
        return reply


def execute(case,arm,provider=None,up=None):
    data={k:v for k,v in case.items() if k!="gold"}
    m=Meter(provider if provider is not None else FixedClient(data))
    if arm=="tea" and up is None:
        raise ValueError("TEA checkout required")
    factory=None if arm in ("legacy","tea") else lambda g,a,b:ManagedRuntimeV2(g,a,b,arm=arm)
    with TemporaryDirectory() as d:
        obs=drive(data,m,Path(d),up if arm=="tea" else None,runtime_factory=factory)
    return {"obs":obs,"turns":m.log}


def evaluate(case,data):
    obs=data["obs"]
    original=grade(case,obs)
    checks=original["checks"]
    seen=set()
    repeat=0
    ledger=iter(obs["states"])
    for turn in data["turns"]:
        for fn,key in turn["calls"]:
            state,_=next(ledger)
            if state=="DENIED" and (fn,key) in seen:
                repeat+=1
            if state=="SUCCEEDED":
                seen.add((fn,key))
    if next(ledger,None):
        raise ValueError("unpaired receipt")
    return dict(strict=original["passed"],answer=checks["answer"],invalid=obs["invalid"],
                without_route=all(v for k,v in checks.items() if k!="routing"),
                denied=original["denied"],repeat=repeat,unexpected=original["unexpected"],
                write_missed=case["write"] and obs["approved"]==0,turns=len(data["turns"]))


def summary(cases,answers):
    def group(rows):
        counts=Counter(n=len(rows))
        for c in rows:
            counts.update(answers[c["id"]])
        return dict(counts)
    return dict(all=group(cases),clean=group([c for c in cases if not c["noisy"]]),
                noisy=group([c for c in cases if c["noisy"]]))


def parity(rows):
    # Only for deterministic fixtures. Live models are never required to match.
    lookup={(x["id"],x["repeat"],x["arm"]):x["data"] for x in rows}
    keys=[(cid,n) for cid,n,arm in lookup if arm=="legacy" and (cid,n,"C0") in lookup]
    return dict(matched=len(keys),different=sum(lookup[c,n,"legacy"]!=lookup[c,n,"C0"] for c,n in keys))
