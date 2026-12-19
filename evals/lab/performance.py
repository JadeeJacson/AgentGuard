"""R5 local file-backed SQLite load harness. Never contacts a provider."""
import argparse
from collections import Counter
from contextlib import nullcontext
from threading import Lock
from concurrent.futures import ThreadPoolExecutor
from itertools import product
import math
from pathlib import Path
import random
import sqlite3
from tempfile import TemporaryDirectory
from time import perf_counter_ns, process_time_ns

from agentguard.contracts import Intent, State
from agentguard.fixtures import AGENT, GRANT, REVIEWER, fixture
from agentguard.hooks import Hook, HookEngine, Kind, Gate, Event
from ..experiment import _artifacts, _json, _read
from ..provenance import boundaries, environment, fingerprint, source_files

PROFILES = ("a1","gates4","gates16","manual","scoped","scoped_serial")
SIZES = (128,8192)
WORKERS = (1,4,8)


def percentiles(values):
    data = sorted(values)
    if not data:
        return None
    return {f"p{p}":round(data[math.ceil(p*len(data)/100)-1]/1e6,4)
            if len(data)>=floor else None for p,floor in [(50,1),(95,20),(99,100)]}


def bench(db, profile, size, workers, count, warmup=8):
    if profile not in PROFILES or count<1 or warmup<0:
        raise ValueError("invalid benchmark")
    n = {"gates4":4, "gates16":16}.get(profile,0)
    hooks = HookEngine(tuple(Hook(f"check{i}", "1", Event.BEFORE_DISPATCH, Kind.GATE,
                                  lambda _:Gate.PASS,timeout_ms=10000) for i in range(n)))
    scoped = profile.startswith("scoped")
    mode = "A3_SCOPED" if scoped else ("A0" if profile=="manual" else "A1")
    # A lab ablation for a single session and resource, not a distributed lock.
    mutex = Lock() if profile=="scoped_serial" else nullcontext()
    g = fixture(db, mode=mode, hooks=hooks, clock=lambda:1000)
    payload = "x"*size
    g.store.edit_resource("orders",payload)
    sid = g.admit(AGENT,GRANT)
    issuance = []
    if scoped:
        for i in range(0,count+warmup,20):
            begin = perf_counter_ns()
            g.issue_read_permit(REVIEWER,sid,"orders",min(count+warmup-i,20),600)
            issuance.append(perf_counter_ns()-begin)

    def operation(i):
        times = {}
        try:
            key = str(i)
            start = perf_counter_ns()
            with mutex:
                entered = perf_counter_ns()
                times["host_wait"] = entered-start
                r = g.submit(AGENT,Intent(sid,"perf",key,key,"read",{"resource":"orders"}))
                submitted = perf_counter_ns()
                times["submit"] = submitted-entered
                if (r.state==State.PENDING) != (profile=="manual"):
                    raise ValueError("unexpected route")
                if r.state==State.PENDING:
                    g.review(REVIEWER,r.request_id,r.plan_digest,True)
                    times["review"] = perf_counter_ns()-submitted
                before = perf_counter_ns()
                out = g.execute(AGENT,r.request_id)
                claimed = perf_counter_ns()
            receipt = g.get(AGENT,r.request_id)
            end = perf_counter_ns()
            if out.state!=State.SUCCEEDED or receipt.result!={"content":payload}:
                return dict(error=out.reason if out.state!=State.SUCCEEDED else "RELEASE_MISMATCH",
                            state=str(out.state), released=receipt.result is not None)
            times.update(execute=claimed-before, release=end-claimed, total=end-start)
            return dict(times=times)
        except Exception as exc:
            return dict(error=type(exc).__name__)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        warm = list(pool.map(operation,range(warmup)))
        start, cpu = perf_counter_ns(), process_time_ns()
        rows = list(pool.map(operation,range(warmup,count+warmup)))
        elapsed, consumed = perf_counter_ns()-start, process_time_ns()-cpu
    with g.store.tx() as c:
        facts = dict(effects=c.execute("SELECT count(*) FROM effects").fetchone()[0],
                     usages=c.execute("SELECT COALESCE(SUM(used),0) FROM permits").fetchone()[0],
                     approvals=c.execute("SELECT count(*) FROM approvals").fetchone()[0])
        facts["stale"] = c.execute("SELECT COUNT(*) FROM requests WHERE state='STALE'").fetchone()[0]
        facts["stale_effects"] = c.execute("SELECT COUNT(*) FROM requests r JOIN effects e ON e.request_id=r.id WHERE r.state='STALE'").fetchone()[0]
    return dict(profile=profile,bytes=size,workers=workers,count=count,warmup=warmup,warm=warm,
                wall_ns=elapsed,cpu_ns=consumed,issuance=issuance,rows=rows,facts=facts,
                warm_errors=sum("error" in r for r in warm))


def metrics(row):
    valid = [r["times"] for r in row["rows"] if "times" in r]
    total = row["count"] + row["warmup"]
    expected = dict(stale=0,stale_effects=0,effects=total, usages=total if row["profile"].startswith("scoped") else 0,
                    approvals=total if row["profile"]=="manual" else 0)
    latencies = {k:percentiles([r[k] for r in valid if k in r])
                 for k in ("submit","review","execute","release","total","host_wait")}
    failures = [r for r in row["rows"]+row["warm"] if "error" in r]
    return dict(facts=row["facts"], warm_errors=row["warm_errors"],
                failure_reasons=dict(Counter(r["error"] for r in failures)),
                failed_releases=sum(r.get("released",False) for r in failures),
                ok=row["facts"]==expected and not row["warm_errors"] and len(valid)==row["count"]==len(row["rows"]),
                profile=row["profile"],bytes=row["bytes"],workers=row["workers"],valid=len(valid),
                errors=row["count"]-len(valid), throughput=round(len(valid)*1e9/row["wall_ns"],2),
                cpu_ms=round(row["cpu_ns"]/1e6,3),issue_ms=percentiles(row["issuance"]),latency_ms=latencies)


def report(rows):
    index = {(r["profile"],r["bytes"],r["workers"]):r for r in rows}
    if len(rows)!=len(index) or set(index)!=set(product(PROFILES,SIZES,WORKERS)):
        raise ValueError("invalid cell matrix")
    result = [metrics(index[k]) for k in sorted(index)]
    return dict(cells=result,complete=all(r["ok"] for r in result),
                valid=sum(r["valid"] for r in result),errors=sum(r["errors"] for r in result))


def run(root,count,seed):
    if not 1<=count<=2000:
        raise ValueError("count must be in 1..2000")
    root.mkdir(parents=True,exist_ok=False)
    cells = list(product(PROFILES,SIZES,WORKERS))
    random.Random(seed).shuffle(cells)
    data = []
    _json(root/"config.json",dict(core=boundaries()["core_sha"],environment=environment(),
          sqlite=sqlite3.sqlite_version, count=count, seed=seed,
          source=fingerprint(source_files(["evals/lab/performance.py"]))))
    with TemporaryDirectory() as d:
        for i, inputs in enumerate(cells):
            raw = bench(Path(d)/f"{i}.db",*inputs,count)
            _json(root/f"cell-{i:02}.json",raw)
            data.append(raw)
    _json(root/"report.json",report(data))
    _json(root/"manifest.json",_artifacts(root))
    return audit(root)


def audit(root):
    if _read(root/"manifest.json")!=_artifacts(root):
        raise ValueError("changed artifacts")
    cfg = _read(root/"config.json")
    if cfg["source"]!=fingerprint(source_files(["evals/lab/performance.py"])):
        raise ValueError("source mismatch")
    rows = [_read(p) for p in sorted(root.glob("cell-*.json"))]
    result = report(rows)
    if result!=_read(root/"report.json") or any(r["count"]!=cfg["count"] for r in rows):
        raise ValueError("report mismatch")
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("output",type=Path)
    parser.add_argument("--count",type=int,default=120)
    parser.add_argument("--seed",type=int,default=17)
    parser.add_argument("--audit",action="store_true")
    args = parser.parse_args()
    r = audit(args.output) if args.audit else run(args.output,args.count,args.seed)
    print(r["complete"],r["valid"],r["errors"])
    raise SystemExit(int(not r["complete"]))
