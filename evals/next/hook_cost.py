"""Paired local timings. Measure dispatch, callbacks, audit and the complete read separately."""
import argparse
import math
import random
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns as clock

from agentguard.contracts import Intent, State
from agentguard.fixtures import AGENT, GRANT, fixture
from agentguard.hooks import HookEngine, Hook, Event, Kind, Gate
from ..experiment import _json, _read, _artifacts
from ..provenance import environment, boundaries, source_files

COUNTS=(0,1,4,16)


def engine(event,n):
    return HookEngine(tuple(Hook(f"h{i}","1",event,Kind.GATE,lambda _:Gate.PASS,
                                 timeout_ms=10000) for i in range(n)))


def quant(values):
    data=sorted(values)
    return {f"p{q}":round(data[math.ceil(q*len(data)/100)-1]/1000,3)
            for q in (50,95,99) if len(data)>=({50:1,95:20,99:100}[q])}


def summarize(rows):
    result={}
    for label,blocks in rows.items():
        if not blocks or any(set(b)!=set(map(str,COUNTS)) for b in blocks):
            raise ValueError("missing treatment")
        result[label]={}
        for n in map(str,COUNTS):
            fields=blocks[0][n]
            result[label][n]={k:quant([b[n][k] for b in blocks]) for k in fields}
            result[label][n]["delta_us"]={k:quant([b[n][k]-b["0"][k] for b in blocks]) for k in fields}
    return result


def micro(rng,size,nblocks):
    event=Event.BEFORE_MODEL
    payload={"context":{"history":[{"content":"x"*size}]}}
    engines={k:engine(event,k) for k in COUNTS}
    rows=[]
    for i in range(nblocks+25):
        block={}
        for k in rng.sample(COUNTS,len(COUNTS)):
            start=clock()
            out=engines[k].dispatch(event,payload)
            end=clock()
            if out.gate!=Gate.PASS or len(out.traces)!=k:
                raise ValueError("invalid dispatch")
            block[str(k)]={"dispatch":end-start,"traced":sum(t["duration_ns"] for t in out.traces)}
        if i>=25:
            rows.append(block)
    return rows


def full(rng,root,nblocks):
    gateways={}
    timings={}
    def instrument(g):
        original=g.hooks.dispatch
        def dispatch(event,payload):
            start=clock()
            out=original(event,payload)
            elapsed=clock()-start
            timings["all_dispatch"]+=elapsed
            if event==Event.BEFORE_DISPATCH:
                timings["target_dispatch"]+=elapsed
            return out
        g.hooks.dispatch=dispatch
        hook=g._hook
        def audited(*a,**kw):
            start=clock()
            out=hook(*a,**kw)
            timings["all_hook_with_log"]+=clock()-start
            return out
        g._hook=audited
    for k in COUNTS:
        g=fixture(root/f"{k}.db",hooks=engine(Event.BEFORE_DISPATCH,k),clock=lambda:1000)
        sid=g.admit(AGENT,GRANT)
        instrument(g)
        gateways[k]=(g,sid)
    rows=[]
    for i in range(nblocks+16):
        block={}
        for k in rng.sample(COUNTS,len(COUNTS)):
            g,sid=gateways[k]
            timings=dict(all_dispatch=0,target_dispatch=0,all_hook_with_log=0)
            req=Intent(sid,"cost",str(i),str(i),"read",{"resource":"orders"})
            start=clock()
            r=g.submit(AGENT,req)
            effect=g.execute(AGENT,r.request_id)
            value=g.get(AGENT,r.request_id).result
            timings["end_to_end"]=clock()-start
            if effect.state!=State.SUCCEEDED or value!={"content":"7\n11"} or timings["target_dispatch"]<=0:
                raise ValueError("read failed")
            block[str(k)]=timings
        if i>=16:
            rows.append(block)
    return rows


def run(root,seed=17,n=320):
    if not 1<=n<=5000:
        raise ValueError("blocks out of range")
    rng=random.Random(seed)
    root.mkdir(parents=True,exist_ok=False)
    with TemporaryDirectory() as tmp:
        rows={f"before_model_{size}":micro(rng,size,n) for size in (128,8192,65536)}
        rows["sqlite_read"]=full(rng,Path(tmp),n)
    _json(root/"config.json",dict(environment=environment(),seed=seed,blocks=n,unit="us",
            core=boundaries()["core_sha"],source=source_files(["evals/next/hook_cost.py"])))
    _json(root/"raw_ns.json",rows)
    _json(root/"report.json",summarize(rows))
    _json(root/"manifest.json",_artifacts(root))
    return audit(root)


def audit(root):
    cfg=_read(root/"config.json")
    rows=_read(root/"raw_ns.json")
    if (_artifacts(root)!=_read(root/"manifest.json") or cfg["source"]!=source_files(["evals/next/hook_cost.py"])
            or cfg["core"]!=boundaries()["core_sha"] or len(rows)!=4
            or any(len(v)!=cfg["blocks"] for v in rows.values()) or summarize(rows)!=_read(root/"report.json")):
        raise ValueError("hook benchmark mismatch")
    return summarize(rows)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("output",type=Path)
    p.add_argument("--blocks",type=int,default=320)
    p.add_argument("--seed",type=int,default=17)
    p.add_argument("--audit",action="store_true")
    a=p.parse_args()
    r=audit(a.output) if a.audit else run(a.output,a.seed,a.blocks)
    for label,profiles in r.items():
        print(label,"median us",{n:{k:q["p50"] for k,q in x.items() if k!="delta_us"} for n,x in profiles.items()})
