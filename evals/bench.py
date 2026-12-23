"""Opt-in local latency probe, not a cross-machine or production benchmark."""
import argparse
import json
import math
from pathlib import Path
import statistics
import tempfile
from time import perf_counter_ns

from agentguard.fixtures import fixture, AGENT, GRANT
from agentguard.contracts import Intent, State
from agentguard.hooks import Event, Hook, HookEngine, Kind, Gate


def probe(n):
    out={}
    configs={
        "no_optional_hook":HookEngine(),
        "observe":HookEngine((Hook("obs","1",Event.AFTER_TOOL,Kind.OBSERVE,lambda _:None),)),
        "gate":HookEngine((Hook("gate","1",Event.BEFORE_CLAIM,Kind.GATE,lambda _:Gate.PASS),)),
    }
    with tempfile.TemporaryDirectory() as tmp:
        for name,engine in configs.items():
            g=fixture(Path(tmp)/(name+".sqlite"),hooks=engine)
            sid=g.admit(AGENT,GRANT)
            samples=[]
            for i in range(n+10):
                t=perf_counter_ns()
                r=g.submit(AGENT,Intent(sid,"bench",str(i),str(i),"read",{"resource":"orders"}))
                g.execute(AGENT,r.request_id)
                result=g.get(AGENT,r.request_id)
                if result.state != State.SUCCEEDED or result.result is None:
                    raise AssertionError("benchmark path failed")
                if i>=10:
                    samples.append((perf_counter_ns()-t)/1e6)
            ordered=sorted(samples)
            out[name]={"n":n,"p50_ms":round(statistics.median(samples),3),
                       "p95_ms":round(ordered[math.ceil(.95*n)-1],3)}
    return out


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--n",type=int,default=100)
    args=p.parse_args()
    if not 10<=args.n<=10000:p.error("n must be 10..10000")
    print(json.dumps(probe(args.n),indent=2))
