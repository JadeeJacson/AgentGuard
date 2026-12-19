"""Matched matrices with raw evidence, exact joins and offline regrading."""
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import random
from ..experiment import _artifacts, _json, _read
from ..provenance import ROOT, boundaries, environment, fingerprint, source_files
from .permits import MODES
from .workloads import workloads
from .trials import episode, evaluate


def design(study):
    if study == "r2":
        return workloads(), {m:(m,False) for m in MODES}
    if study == "r4":
        from .factorial import scenarios, ARMS
        return scenarios(), {**ARMS, "gate-preflight":("density",True)}
    raise ValueError("unknown study")


def summary(study, rows):
    cases, arms = design(study)
    keys = {(c["id"],a) for c in cases for a in arms}
    index = {(r["id"],r["arm"]): r for r in rows}
    if set(index) != keys or len(rows) != len(index):
        raise ValueError("missing or duplicate cells")
    grades = {}
    for c in cases:
        for arm in arms:
            row = index[c["id"],arm]
            g = evaluate(c,row["evidence"])
            if g != row["grade"]:
                raise ValueError("grade mismatch")
            grades[c["id"],arm] = g
    def totals(group, arm):
        items = [grades[c["id"],arm] for c in group]
        counts = Counter()
        failures = Counter()
        for g in items:
            counts.update({k:v for k,v in g.items() if k!="violations"})
            failures.update(g["violations"])
        return dict(counts, n=len(items), flags=dict(failures))
    def aggregate(group):
        return {a:totals(group,a) for a in arms}
    overall = aggregate(cases)
    report = dict(overall=overall,
                  by_split={s:aggregate([c for c in cases if c["split"]==s]) for s in sorted({c["split"] for c in cases})},
                  families={f:aggregate([c for c in cases if c["family"]==f]) for f in sorted({c["family"] for c in cases})})
    if study == "r2":
        report["pairs_vs_manual"] = {}
        for a in arms:
            diffs = [grades[c["id"],a]["decisions"] - grades[c["id"],"manual"]["decisions"] for c in cases]
            report["pairs_vs_manual"][a] = dict(fewer=sum(x<0 for x in diffs), more=sum(x>0 for x in diffs),
                                               equal=diffs.count(0), net=sum(diffs))
        report["weighted_cost"] = {str(w):{a:v["reviews"]+w*v["proposals"]+v["revoked"]
                                           for a,v in overall.items()} for w in [0.5,1,1.5,2,3]}
    else:
        from .factorial import contrasts
        report["contrasts"] = contrasts(cases, grades)
    return report


def source(study):
    paths = ["permits","trials","matrix","workloads"] + (["factorial"] if study=="r4" else [])
    return fingerprint(source_files(["evals/lab/"+p+".py" for p in paths]))


def audit(root):
    if _artifacts(root) != _read(root/"manifest.json"):
        raise ValueError("integrity failure")
    config = _read(root/"config.json")
    study = config["study"]
    if (config["suite"] != fingerprint(design(study)) or config["source"] != source(study)
            or config["core"] != boundaries()["core_sha"]):
        raise ValueError("version mismatch")
    rows = [json.loads(line) for line in (root/"evidence.jsonl").read_text(encoding="utf-8").splitlines()]
    report = summary(study,rows)
    if report != _read(root/"report.json"):
        raise ValueError("report mismatch")
    return report


def run(study, root, seed=37):
    cases, arms = design(study)
    root.mkdir(parents=True, exist_ok=False)
    config = dict(study=study, suite=fingerprint((cases,arms)), seed=seed,
                  core=boundaries()["core_sha"], source=source(study), environment=environment())
    _json(root/"config.json", config)
    _json(root/"cases.json",cases)
    jobs = [(c,a) for c in cases for a in arms]
    random.Random(seed).shuffle(jobs)
    rows = []
    with TemporaryDirectory() as work, (root/"evidence.jsonl").open("x",encoding="utf-8") as out:
        for num,(c,a) in enumerate(jobs):
            mode, enforce = arms[a]
            obs = episode(c,mode,Path(work)/f"{num}.sqlite",enforce,preflight=a=="gate-preflight")
            row = dict(id=c["id"],arm=a,evidence=obs,grade=evaluate(c,obs))
            out.write(json.dumps(row, sort_keys=True)+"\n")
            rows.append(row)
    report = summary(study,rows)
    _json(root/"report.json",report)
    _json(root/"manifest.json",_artifacts(root))
    return audit(root)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("study",choices=["r2","r4"])
    parser.add_argument("output",type=Path)
    parser.add_argument("--audit",action="store_true")
    parser.add_argument("--seed",type=int,default=37)
    args = parser.parse_args()
    if args.audit and _read(args.output/"config.json")["study"] != args.study:
        parser.error("study mismatch")
    result = audit(args.output) if args.audit else run(args.study,args.output,args.seed)
    print(json.dumps(result["overall"],indent=2))
    if args.study=="r4":
        from .factorial import validate_controls
        if not validate_controls(result):
            raise SystemExit("unexpected negative control")
    for a, v in result["overall"].items():
        if (args.study=="r2" or a.startswith("gate")) and v["passed"]!=v["n"]:
            raise SystemExit(1)
