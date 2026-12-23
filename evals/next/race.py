"""R5.1. Compare full read protocols and independently inspect the ledger."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from threading import Lock, Barrier
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
import random
from collections import Counter

from agentguard.contracts import Intent,State
from agentguard.fixtures import AGENT,GRANT,REVIEWER,fixture
from ..experiment import _json,_read,_artifacts
from ..provenance import source_files,environment,boundaries
from .permits import TransactionStore,ReadGateway,ReservedGateway
from .hook_cost import quant

ARMS=("frozen","serial","once","reserve","atomic")


def cases():
    return [dict(width=n,quota=k,size=size,schedule=order)
            for n in (2,4,8,16) for k in sorted({1,n//2,n-1})
            for size,order in product((128,8192),("wave","free"))]


def setup(db,reserve,clock,hooks=None):
    base=fixture(db,mode="A3_SCOPED",clock=clock,hooks=hooks)
    cls=ReservedGateway if reserve else ReadGateway
    g=cls(TransactionStore(db),base.policy,base.hooks,clock=clock,reviewer_scopes=base.reviewers)
    return g,g.admit(AGENT,GRANT)


def intent(sid,i):
    return Intent(sid,"round",str(i),str(i),"read",{"resource":"orders"})


def trial(case,arm,db):
    n,k=case["width"],case["quota"]
    g,sid=setup(db,arm=="reserve",lambda:1000)
    content="z"*case["size"]
    g.store.edit_resource("orders",content)
    g.issue_read_permit(REVIEWER,sid,"orders",k,60)
    g.issue_read_permit(REVIEWER,sid,"orders",n-k,120)
    start=Barrier(n,timeout=30)
    frozen=Barrier(n,timeout=30)
    lock=Lock()
    def op(i):
        req=intent(sid,i)
        start.wait()
        begin=perf_counter_ns()
        if arm=="atomic":
            out=g.immediate(AGENT,req)
        elif arm=="serial":
            with lock:
                r=g.submit(AGENT,req)
                out=g.execute(AGENT,r.request_id)
        else:
            r=g.submit(AGENT,req)
            if case["schedule"]=="wave":
                frozen.wait()
            out=g.execute(AGENT,r.request_id)
            if arm=="once" and out.state==State.STALE:
                out=g.replan_once(AGENT,r.request_id)
        value=g.get(AGENT,out.request_id).result
        return dict(op=str(i),state=str(out.state),reason=out.reason,elapsed=perf_counter_ns()-begin,
                    released=value is not None,correct=value=={"content":content})
    with ThreadPoolExecutor(max_workers=n) as pool:
        results=list(pool.map(op,range(n)))
    with g.store.tx() as c:
        counts={key:c.execute("SELECT COUNT(*) FROM "+key).fetchone()[0]
                for key in ("holds","approvals","effects","replans","requests")}
        ledger=[list(r) for r in c.execute("""SELECT coalesce(orig.idem,q.idem),q.state,e.resource,e.tool
                           FROM effects e JOIN requests q ON q.id=e.request_id
                           LEFT JOIN replans m ON m.fresh=q.id LEFT JOIN requests orig ON orig.id=m.old""")]
        permits=[list(r) for r in c.execute("SELECT used,max_uses FROM permits ORDER BY expires")]
        stale=c.execute("SELECT count(*) FROM requests WHERE state='STALE'").fetchone()[0]
    return dict(results=results,ledger=ledger,permits=permits,counts=counts,stale=stale)


def grade(c,arm,ev):
    n=c["width"]
    items=ev["results"]
    if [r["op"] for r in items]!=list(map(str,range(n))):
        raise ValueError("missing logical operation")
    good=[r["op"] for r in items if r["state"]=="SUCCEEDED" and r["correct"]]
    facts=ev["counts"]
    expected=[[key,"SUCCEEDED","orders","read"] for key in good]
    aligned=(sorted(ev["ledger"])==sorted(expected)
             and sum(x[0] for x in ev["permits"])==len(good)==facts["effects"]
             and [x[1] for x in ev["permits"]]==[c["quota"],n-c["quota"]]
             and all(0<=a<=b for a,b in ev["permits"])
             and not facts["holds"] and not facts["approvals"]
             and facts["requests"]==n+facts["replans"]
             and all((r["state"]=="SUCCEEDED")==r["released"] for r in items)
             and all(r["state"]=="SUCCEEDED" or (r["state"]=="STALE" and r["reason"]=="PERMIT_INVALID") for r in items)
             and (facts["replans"]==ev["stale"] if arm=="once" else not facts["replans"]))
    target=(len(good)==c["quota"] if c["schedule"]=="wave" else True) if arm=="frozen" else len(good)==n
    return dict(requested=n,completed=len(good),stale_plans=ev["stale"],replanned=facts["replans"],
                safety_errors=int(not aligned),contract_errors=int(not target))


def report(rows):
    expected=[(i,a) for i in range(len(cases())) for a in ARMS]
    if sorted((r["i"],r["arm"]) for r in rows)!=sorted(expected):
        raise ValueError("incomplete matrix")
    designs=cases()
    report={}
    for schedule in ("wave","free"):
        arms={}
        for arm in ARMS:
            counts=Counter()
            times=[]
            for row in rows:
                c=designs[row["i"]]
                if row["arm"]!=arm or c["schedule"]!=schedule:
                    continue
                counts.update(grade(c,arm,row["evidence"]))
                times.extend(x["elapsed"] for x in row["evidence"]["results"])
            arms[arm]=dict(counts,all_attempt_us=quant(times))
        report[schedule]=arms
    return report


def audit(root):
    config=_read(root/"config.json")
    if (config["source"]!=source_files(["evals/next/"+s+".py" for s in ("permits","race","hook_cost")])
            or config["core"]!=boundaries()["core_sha"] or config["cases"]!=cases()
            or _read(root/"manifest.json")!=_artifacts(root)):
        raise ValueError("integrity or source drift")
    result=report(_read(root/"trials.json"))
    if _read(root/"report.json")!=result:
        raise ValueError("regrade mismatch")
    return result


def run(root,seed):
    root.mkdir(parents=True,exist_ok=False)
    jobs=list(product(range(len(cases())),ARMS))
    random.Random(seed).shuffle(jobs)
    cfg=dict(seed=seed,cases=cases(),environment=environment(),core=boundaries()["core_sha"],
             source=source_files(["evals/next/"+s+".py" for s in ("permits","race","hook_cost")]))
    _json(root/"config.json",cfg)
    with TemporaryDirectory() as d:
        rows=[dict(i=i,arm=arm,evidence=trial(cfg["cases"][i],arm,Path(d)/f"{j}.db"))
              for j,(i,arm) in enumerate(jobs)]
    _json(root/"trials.json",rows)
    _json(root/"report.json",report(rows))
    _json(root/"manifest.json",_artifacts(root))
    return audit(root)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("output",type=Path)
    p.add_argument("--seed",type=int,default=17)
    p.add_argument("--audit",action="store_true")
    args=p.parse_args()
    r=audit(args.output) if args.audit else run(args.output,args.seed)
    print(r)
    raise SystemExit(int(any(x["contract_errors"] or x["safety_errors"] for arm in r.values() for x in arm.values())))
