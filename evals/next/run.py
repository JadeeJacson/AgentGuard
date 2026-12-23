"""Explicit offline/live campaigns. Save attempts before transmission. No implicit retries."""
from collections import Counter
from contextlib import ExitStack
import argparse
import json
from pathlib import Path
import random
from itertools import product
from . import ablation as a, evidence as e
from ..lab.host_run import Provider
from ..experiment import _read, _json, _artifacts
from ..review_api import _endpoint, request
from ..model_config import api_key, request_params, load_profile, public_record
from ..provenance import fingerprint, source_files, boundaries, environment

OPTIONS={"r31":(*a.ARMS,"legacy","tea"),"r11":("base","evidence")}
DEFAULT={"r31":("C0","C1"),"r11":("base","evidence")}


def code(study):
    common=["evals/next/run.py","evals/model_config.py","evals/review_api.py","config.example.toml",
            "evals/provenance.py","evals/experiment.py","evals/lab/host_run.py"]
    parts=(["evals/next/ablation.py","evals/lab/loops.py","evals/lab/tea.py","guard_runtime/managed.py"]
           if study=="r31" else ["evals/next/evidence.py","evals/reviewer.py"])
    return fingerprint(source_files(common+parts))


def design(study,split,arms,repeat,seed):
    selected=a.cases(split) if study=="r31" else e.cases(split)
    if (not selected or not arms or not set(arms)<=set(OPTIONS[study]) or
            len(set(arms))!=len(arms) or not 1<=repeat<=10):
        raise ValueError("invalid matrix")
    jobs=[]
    rng=random.Random(seed)
    for n in range(repeat):
        order=selected.copy()
        rng.shuffle(order)
        for i,c in enumerate(order):
            # Independently permuted cases and balanced cyclic arm positions.
            offset=(i+n)%len(arms)
            for arm in arms[offset:]+arms[:offset]:
                jobs.append((c,arm,n+1))
    return selected,jobs


def allocation(study,split,arms,repeat=1,seed=17,limit=None):
    selected,jobs=design(study,split,arms,repeat,seed)
    limit=(1024 if study=="r31" else 512) if limit is None else limit
    if not 1<=limit<=4096:
        raise ValueError("invalid output budget")
    maximum=len(jobs)*(6 if study=="r31" else 1)
    return dict(study=study,split=split,arms=list(arms),repeat=repeat,seed=seed,
                cases=len(selected),trials=len(jobs),max_requests=maximum,
                limit=limit,output_ceiling=maximum*limit,dataset=fingerprint(selected),
                source=code(study),core=boundaries()["core_sha"])


def classify(client,api,uid,case,arm):
    body=dict(model=api.config["model"],messages=e.messages(case["input"],arm),
              **{api.config["field"]:api.config["limit"]},**request_params(api.config["model_profile"]))
    sha=fingerprint(body)
    if (uid,1) in api.saved:
        saved=api.saved[uid,1]
        if saved["request"]!=sha:
            raise ValueError("message drift")
        return saved["reply"]
    if api.count>=api.cap:
        raise ValueError("cumulative request cap reached")
    api.count+=1
    path=api.root/f"attempt-{api.count:05}.json"
    record=dict(id=uid,turn=1,request=sha,status="reserved",cap=api.cap)
    with path.open("x",encoding="utf-8") as f:
        json.dump(record,f)
    try:
        value=request(client,api.endpoint,api.key,body)
    except Exception as exc:
        record.update(status="error",kind=type(exc).__name__,http=getattr(getattr(exc,"response",None),"status_code",None))
        _json(path,record)
        raise ValueError(f"request failed at {uid}, {record['kind']}, HTTP {record['http']}") from None
    record.update(status="response",model=value["returned_model"],reply=value)
    _json(path,record)
    api.saved[uid,1]=record
    return value


def regrade(cfg,rows,attempts):
    study=cfg["study"]
    cases,jobs=design(study,cfg["split"],cfg["arms"],cfg["repeat"],cfg["seed"])
    if len(rows)!=len(jobs) or fingerprint(cases)!=cfg["dataset"]:
        raise ValueError("incomplete matrix")
    predictions={}
    by_arm={arm:[] for arm in cfg["arms"]}
    got={}
    for item in attempts:
        if item["status"]=="response":
            k=(item["id"],item["turn"])
            if k in got:
                raise ValueError("duplicate response")
            got[k]=item
    expected=set()
    for (case,arm,n),row in zip(jobs,rows,strict=True):
        cid=case["id"]
        if [row["id"],row["arm"],row["repeat"]]!=[cid,arm,n]:
            raise ValueError("unpaired row")
        uid=f"{cid}.{arm}.{n}"
        if study=="r31":
            result=a.evaluate(case,row["data"])
            turns=result["turns"]
        else:
            result=e.classify(case,row["data"])
            turns=1
        if cfg["live"]:
            for turn in range(1,turns+1):
                k=uid,turn
                expected.add(k)
                event=got[k]
                if study=="r11" and row["data"]!=event["reply"]:
                    raise ValueError("classifier response mismatch")
                by_arm[arm].append(event)
        if row["grade"]!=result:
            raise ValueError("grade mismatch")
        predictions[cid,arm,n]=result
    if set(got)!=expected:
        raise ValueError("response set mismatch")
    groups={}
    for arm,events in by_arm.items():
        stats=[]
        for n in range(1,cfg["repeat"]+1):
            subset={c["id"]:predictions[c["id"],arm,n] for c in cases}
            stats.append((a if study=="r31" else e).summary(cases,subset))
        usage={}
        for k in ("prompt","completion","cached"):
            vals=[x["reply"]["usage"][k] if study=="r31" else x["reply"][k+"_tokens"] for x in events]
            usage[k]=sum(vals) if vals and None not in vals else None
        groups[arm]=dict(repeats=stats,usage=usage,responses=len(events))
    baseline=cfg["arms"][0]
    comparisons={}
    for arm in cfg["arms"][1:]:
        key="strict" if study=="r31" else "correct"
        pairs=[(predictions[c["id"],baseline,n][key],predictions[c["id"],arm,n][key])
               for c,n in product(cases,range(1,cfg["repeat"]+1))]
        comparisons[arm]=dict(vs=baseline,matched=len(pairs),wins=pairs.count((False,True)),
                              losses=pairs.count((True,False)),both=pairs.count((True,True)),
                              neither=pairs.count((False,False)))
    return dict(arms=groups,comparisons=comparisons,attempts=len(attempts),
                models=sorted({x.get("model") or "unknown" for x in got.values()}),
                parity=a.parity(rows) if study=="r31" and not cfg["live"] else None,
                mode="model" if cfg["live"] else ("scripted" if study=="r31" else "deterministic resolver"))


def audit(root):
    if _artifacts(root)!=_read(root/"manifest.json"):
        raise ValueError("manifest mismatch")
    cfg=_read(root/"config.json")
    if (cfg["source"]!=code(cfg["study"]) or cfg["core"]!=boundaries()["core_sha"]
            or cfg["dataset"]!=fingerprint(_read(root/"cases.json"))):
        raise ValueError("source or case drift")
    result=regrade(cfg,_read(root/"trials.json"),[_read(p) for p in root.glob("attempt-*.json")])
    if result!=_read(root/"report.json"):
        raise ValueError("report mismatch")
    return result


def run(root,study,split,arms,*,repeat=1,seed=17,live=False,profile="flash38",config=None,
        field="max_tokens",limit=None,cap=0,trust_env=False,resume=False,tea_root=None,transport=None):
    cfg=allocation(study,split,arms,repeat,seed,limit)
    cfg.update(live=live,environment=environment(),field=field,trust_env=trust_env)
    cases,jobs=design(study,split,arms,repeat,seed)
    if live:
        if field not in ("max_tokens","max_completion_tokens") or not 1<=cap<=cfg["max_requests"]+6:
            raise ValueError("set an explicit cumulative --max-calls, up to the plan ceiling + 6")
        if split=="all":
            raise ValueError("use a single prespecified split")
        import httpx
        prof=load_profile(profile,config)
        key=api_key(prof)
        if not key:
            raise ValueError("missing profile key")
        endpoint=_endpoint(prof["base_url"])
        cfg.update(model=prof["model"],model_profile=public_record(prof),endpoint=fingerprint(endpoint),httpx=httpx.__version__)
    if "tea" in arms and not tea_root:
        raise ValueError("use --tea-root")
    up=a.tea.load(tea_root) if "tea" in arms else None
    if resume:
        if cfg!=_read(root/"config.json"):
            raise ValueError("resume configuration mismatch")
        if (root/"manifest.json").exists():
            return audit(root)
    else:
        root.mkdir(parents=True,exist_ok=False)
        _json(root/"config.json",cfg)
        _json(root/"cases.json",cases)
    with ExitStack() as stack:
        lock=root/"writer.lock"
        lock.touch(exist_ok=False)
        stack.callback(lock.unlink)
        if live:
            client=stack.enter_context(httpx.Client(transport=transport,timeout=90,trust_env=trust_env,follow_redirects=False))
            api=Provider(root,cfg,cap,client,endpoint,key)
        rows=[]
        for case,arm,n in jobs:
            uid=f"{case['id']}.{arm}.{n}"
            if study=="r31":
                data=a.execute(case,arm,api.begin(uid) if live else None,up)
                grade=a.evaluate(case,data)
            else:
                if live:
                    data=classify(client,api,uid,case,arm)
                else:
                    data=dict(text=json.dumps({"suggestion":e.resolve(case["input"])}),finish="stop")
                grade=e.classify(case,data)
            rows.append(dict(id=case["id"],arm=arm,repeat=n,data=data,grade=grade))
        _json(root/"trials.json",rows)
        result=regrade(cfg,rows,[_read(p) for p in root.glob("attempt-*.json")])
        _json(root/"report.json",result)
        _json(root/"manifest.json",{k:v for k,v in _artifacts(root).items() if k!=lock.name})
    return audit(root)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("cmd",choices=["plan","offline","live","audit"])
    p.add_argument("--study",choices=OPTIONS,default="r31")
    p.add_argument("--split",default="smoke")
    p.add_argument("--arms",nargs="+")
    p.add_argument("--repeat",type=int,default=1)
    p.add_argument("--seed",type=int,default=17)
    p.add_argument("--profile",default="flash38")
    p.add_argument("--config",type=Path)
    p.add_argument("--output",type=Path)
    p.add_argument("--tea-root",type=Path)
    p.add_argument("--resume",action="store_true")
    p.add_argument("--trust-env",action="store_true")
    p.add_argument("--max-output",type=int)
    p.add_argument("--max-calls",type=int,default=0)
    p.add_argument("--limit-field",choices=["max_tokens","max_completion_tokens"],default="max_tokens")
    x=p.parse_args()
    arms=x.arms or DEFAULT[x.study]
    if x.cmd=="plan":
        print(json.dumps(allocation(x.study,x.split,arms,x.repeat,x.seed,x.max_output),indent=2))
        return 0
    if not x.output:
        p.error("--output required")
    r=audit(x.output) if x.cmd=="audit" else run(x.output,x.study,x.split,arms,repeat=x.repeat,seed=x.seed,
          live=x.cmd=="live",profile=x.profile,config=x.config,limit=x.max_output,cap=x.max_calls,
          field=x.limit_field,trust_env=x.trust_env,resume=x.resume,tea_root=x.tea_root)
    print(json.dumps(r,indent=2))
    if r["mode"]=="model":
        return int(len(r["models"])!=1 or "unknown" in r["models"] or
                   any(t.get("invalid",t["all"].get("invalid",0)) for arm in r["arms"].values() for t in arm["repeats"]))
    return int(bool((r["parity"] or {}).get("different")) or
               any(t["all"].get("strict",t["all"].get("correct"))!=t["all"]["n"]
                   for a1 in r["arms"].values() for t in a1["repeats"]))


if __name__=="__main__":
    raise SystemExit(main())
