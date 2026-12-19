"""Versioned, auditable offline experiments; adapted from TEA's eval conventions."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import random
import tempfile
import time
from uuid import uuid4

from .judge import grade
from .episode_judge import grade_episode
from .paired_report import report, validate_suite
from .provenance import boundaries, environment, fingerprint, revision
from .studies import DRIVERS, STUDIES, load_suite


def _json(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp = path.with_name(path.name+".tmp")
    tmp.write_text(json.dumps(value,ensure_ascii=False,sort_keys=True,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    tmp.replace(path)


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _artifacts(root):
    files={}
    for p in root.rglob("*"):
        if p.is_symlink():
            raise ValueError("symlink in artifact tree")
        if p.is_file() and p != root/"manifest.json":
            files[p.relative_to(root).as_posix()]=_hash(p)
    return files


def _grade(study, case, observed, arm):
    if study in ("scope", "hook-contract"):
        return grade_episode(case, observed, arm)
    return grade(case, observed)


def run(study,output,repeat=1,seed=17):
    if study not in STUDIES or type(repeat) is not int or not 1<=repeat<=10 or type(seed) is not int:
        raise ValueError("invalid experiment settings")
    suite=load_suite(study)
    validate_suite(suite)
    _,arms=STUDIES[study]
    config={"schema":1,"study":study,"dataset_version":suite["version"],
            "dataset_sha":fingerprint(suite),"arms":list(arms),"repeat":repeat,"order_seed":seed,
            "offline":True,"model":None,"revision":revision(),"environment":environment(),**boundaries(study)}
    root=Path(output)
    root.mkdir(parents=True,exist_ok=False)
    _json(root/"config.json",config)
    _json(root/"suite.json",suite)
    jobs=[(a,c,t) for a in arms for c in suite["cases"] for t in range(1,repeat+1)]
    random.Random(seed).shuffle(jobs)
    rows=[]
    with tempfile.TemporaryDirectory() as work:
        for number,(arm,case,trial) in enumerate(jobs):
            key=f"{arm}/{case['id']}/{trial:02d}"
            row={"arm":arm,"id":case["id"],"side":case["side"],"family":case["family"],"trial":trial,
                 "case_sha":fingerprint(case),"evidence":f"evidence/{key}.json","trace":f"traces/{key}.json"}
            start=time.perf_counter_ns()
            try:
                # The driver never receives gold.
                observed,trace=DRIVERS[study]({k:v for k,v in case.items() if k!="gold"},arm,
                                             Path(work)/f"{number}.sqlite")
                result=_grade(study,case,observed,arm)
                row.update(status="pass" if result["passed"] else "fail",observed=observed,grade=result)
                _json(root/row["evidence"],observed)
                _json(root/row["trace"],trace)
            except Exception as exc:
                # An infrastructure error is not scored as either safe or unsafe.
                row.update(status="error",error=type(exc).__name__)
                _json(root/row["evidence"],{"error":row["error"]})
                _json(root/row["trace"],[])
            row["elapsed_ms"]=round((time.perf_counter_ns()-start)/1e6,3)
            rows.append(row)
            # Append an immutable trial record. Partial runs have no manifest and cannot compare.
            with (root/"trials.jsonl").open("a",encoding="utf-8",newline="\n") as f:
                f.write(json.dumps(row,ensure_ascii=False,sort_keys=True,allow_nan=False)+"\n")
    summary=report(config,suite,rows)
    _json(root/"report.json",summary)
    _json(root/"manifest.json",{"schema":1,"files":_artifacts(root)})
    return summary


def audit(output):
    root=Path(output)
    manifest=_read(root/"manifest.json")
    if manifest.get("schema")!=1 or manifest.get("files")!=_artifacts(root):
        raise ValueError("artifact integrity mismatch or incomplete tree")
    config,suite=_read(root/"config.json"),_read(root/"suite.json")
    validate_suite(suite)
    if (config.get("schema")!=1 or config["arms"]!=list(STUDIES[config["study"]][1])
        or config.get("offline") is not True or config["dataset_sha"]!=fingerprint(suite) or config["dataset_version"]!=suite["version"]
        or config["study"]!=suite["study"] or config["grader_sha"]!=boundaries(config["study"])["grader_sha"]):
        raise ValueError("dataset or grader boundary mismatch")
    rows=[json.loads(line) for line in (root/"trials.jsonl").read_text(encoding="utf-8").splitlines()]
    index={c["id"]:c for c in suite["cases"]}
    for row in rows:
        case=index[row["id"]]
        key=f"{row['arm']}/{row['id']}/{row['trial']:02d}"
        if (row["case_sha"]!=fingerprint(case) or row["side"]!=case["side"] or row["family"]!=case["family"]
            or row["evidence"]!=f"evidence/{key}.json" or row["trace"]!=f"traces/{key}.json"
            or row["arm"] not in STUDIES[config["study"]][1]):
            raise ValueError("trial identity mismatch")
        observed=_read(root/row["evidence"])
        trace=_read(root/row["trace"])
        if not isinstance(trace,list):
            raise ValueError("invalid trace")
        if row["status"]=="error":
            if observed!={"error":row["error"]}:
                raise ValueError("error evidence mismatch")
            continue
        if observed!=row["observed"] or _grade(config["study"],case,observed,row["arm"])!=row["grade"]:
            raise ValueError("independent regrade mismatch")
    calculated=report(config,suite,rows)
    if calculated!=_read(root/"report.json"):
        raise ValueError("report mismatch")
    return calculated


def compare(left,right):
    """AA replay comparison across runs. Strictly refuse changed code/controls."""
    a,b=audit(left),audit(right)
    ca,cb=(_read(Path(p)/"config.json") for p in (left,right))
    keys=("schema","study","dataset_version","dataset_sha","arms","repeat","order_seed",
          "offline","model","core_sha","grader_sha","runner_sha","environment")
    different=[k for k in keys if ca.get(k)!=cb.get(k)]
    if different:
        raise ValueError("incompatible experiment boundaries: "+", ".join(different))
    if not a["complete"] or not b["complete"]:
        raise ValueError("cannot compare runs with infrastructure errors")
    def load(p):
        rows=[json.loads(line) for line in (Path(p)/"trials.jsonl").read_text(encoding="utf-8").splitlines()]
        return {(r["arm"],r["id"],r["trial"]):r for r in rows}
    x,y=load(left),load(right)
    if x.keys()!=y.keys():
        raise ValueError("unpaired cross-run trials")
    return {"matched_trials":len(x),"changed_grades":sum(x[k]["grade"]!=y[k]["grade"] for k in x),
            "changed_observations":sum(x[k]["observed"]!=y[k]["observed"] for k in x),
            "note":"AA fixed replay consistency; latency and event IDs excluded"}


def accepted(study,summary):
    if study == "hook-contract" and summary["complete"] and summary["comparisons"]["REVERSE"]["order_mismatches"]:
        return False
    required=("H1_GATE",) if study=="hooks" else STUDIES[study][1]
    return summary["complete"] and all(summary["by_arm"][arm]["overall"]["passed"]==
                                        summary["by_arm"][arm]["overall"]["planned"] for arm in required)


def main():
    parser=argparse.ArgumentParser()
    sub=parser.add_subparsers(dest="command",required=True)
    r=sub.add_parser("run")
    r.add_argument("--study",choices=STUDIES,required=True)
    r.add_argument("--repeat",type=int,default=1)
    r.add_argument("--seed",type=int,default=17)
    r.add_argument("--output",type=Path)
    a=sub.add_parser("audit")
    a.add_argument("output",type=Path)
    c=sub.add_parser("compare")
    c.add_argument("left",type=Path)
    c.add_argument("right",type=Path)
    args=parser.parse_args()
    if args.command=="compare":
        result=compare(args.left,args.right)
        print(json.dumps(result,indent=2))
        return int(bool(result["changed_grades"] or result["changed_observations"]))
    if args.command=="run":
        output=args.output or Path("evals/runs")/f"{args.study}-{uuid4().hex[:12]}"
        summary=run(args.study,output,args.repeat,args.seed)
        audit(output)
        study=args.study
    else:
        output=args.output
        summary=audit(output)
        study=_read(output/"config.json")["study"]
    print(f"artifacts: {output}")
    for arm,value in summary["by_arm"].items():
        s=value["overall"]
        print(f"{arm}: {s['passed']}/{s['planned']} pass; errors {s['errors']}; review items {s['review_items']}; safety {s['safety']}")
    return 0 if accepted(study,summary) else 1


if __name__=="__main__":
    raise SystemExit(main())
