"""Build an auditable aggregate from offline directories. No API responses exported."""
import argparse
from pathlib import Path
import json
from . import run, race, hook_cost, evidence, ablation
from ..experiment import _read,_json,_artifacts
from ..provenance import ROOT, boundaries, fingerprint, source_files

SEEDS=(17,47,71)
STUDIES=("r31","r11")


def suites():
    return {"r31-"+k:ablation.cases(k) for k in ("smoke","pilot","dev","challenge")} | {
        "r11-"+k:evidence.cases(k) for k in ("smoke","dev","holdout")} | {"r51":race.cases()}


def lock():
    paths=["evals/next/"+p.name for p in (ROOT/"evals/next").glob("*.py")]
    paths+=["guard_runtime/"+p.name for p in (ROOT/"guard_runtime").glob("*.py")]
    return dict(core=boundaries()["core_sha"],scripts=source_files(paths+["evals/lab/archive.py"]),
                campaigns={k:run.code(k) for k in STUDIES},
                datasets={k:dict(n=len(v),sha=fingerprint(v)) for k,v in suites().items()})


def export(root):
    root.mkdir(parents=True,exist_ok=False)
    for k,v in suites().items():
        _json(root/(k+".json"),v)
    _json(root/"manifest.json",_artifacts(root))


def build(root,raw):
    root.mkdir(parents=True,exist_ok=False)
    _json(root/"lock.json",lock())
    groups={"r31":(run,["next31"]),"r11":(run,["next11-"+s for s in ("smoke","dev","holdout")]),
            "race":(race,["race"+str(s) for s in SEEDS]),"hooks":(hook_cost,["hk"+str(s) for s in SEEDS])}
    for name,(module,dirs) in groups.items():
        data={}
        for folder in dirs:
            base=raw/folder
            result=module.audit(base)
            cfg=_read(base/"config.json")
            if cfg.get("live"):
                raise ValueError("offline only")
            data[folder]=dict(config=cfg,report=result,manifest=fingerprint(_read(base/"manifest.json")))
        (root/(name+".json")).write_text(json.dumps(data,sort_keys=True,separators=(",",":"))+"\n",encoding="utf-8")
    _json(root/"manifest.json",_artifacts(root))
    verify(root)


def verify(root):
    manifest = _read(root/"manifest.json")
    if _artifacts(root) != manifest:
        raise ValueError("summary mismatch")
    producer = _read(root/"lock.json")
    if fingerprint(manifest) == "994cc49247e0deaf9cf3123453ed64faf2bce3d857399f0ab20c19281bc13dd1":
        from ..release_lock import check_historical_next
        check_historical_next(producer, lock())
    elif producer != lock():
        raise ValueError("current source mismatch")
    r=_read(root/"r31.json")["next31"]["report"]
    if r["parity"]!={"matched":160,"different":0} or len(r["arms"])!=8 or any(
            t["repeats"][0]["all"]["strict"]!=160 for t in r["arms"].values()):
        raise ValueError("fixture drift")
    for k,v in _read(root/"r11.json").items():
        stats=v["report"]["arms"]["base"]["repeats"][0]["all"]
        if stats["correct"]!=stats["n"] or stats["n"]!=v["config"]["cases"]:
            raise ValueError("resolver drift")
    for v in _read(root/"race.json").values():
        if any(t["safety_errors"] or t["contract_errors"] for m in v["report"].values() for t in m.values()):
            raise ValueError("race audit failure")
    print("Source locks, suite fingerprints, offline summaries and contracts verified.")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("action",choices=["build","verify","export"])
    p.add_argument("directory",type=Path)
    p.add_argument("--runs",type=Path,default=Path("evals/runs"))
    args=p.parse_args()
    if args.action=="build":
        build(args.directory,args.runs)
    else:
        {"verify":verify,"export":export}[args.action](args.directory)
