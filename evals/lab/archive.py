"""Export reviewable suites and publish compact summaries from completed runs."""
import argparse
from pathlib import Path
import json

from ..experiment import _read, _json, _artifacts
from ..provenance import fingerprint, boundaries, source_files
from ..review_api import plan
from ..reviewer import dataset
from ..hook_grid import run as grid
from . import host_run, human, matrix, performance, contention


def suites():
    return {"r1":dataset("plus-dev")["cases"],"r2":matrix.design("r2")[0],
            "r3":host_run.select("all"),"r4":matrix.design("r4")[0],
            "r5-facilitator":[human.schedule(slot) for slot in range(16)]}


def export(root):
    root.mkdir(parents=True, exist_ok=False)
    for name,data in suites().items():
        _json(root/(name+".json"),data)
    _json(root/"manifest.json",_artifacts(root))


def bundle(paths, dest):
    dest.mkdir(parents=True,exist_ok=False)
    checks = grid()
    if not all(r["passed"] for r in checks):
        raise ValueError("hook regression")
    _json(dest/"r1.json",dict(hook_cells=len(checks),passed=sum(r["passed"] for r in checks),
          hook_digest=fingerprint(checks),reviewer={s:plan(s,512) for s in
                                      ("plus-smoke","plus-dev","plus-holdout")}))
    _json(dest/"suites.json",{k:dict(entries=len(v),sha=fingerprint(v)) for k,v in suites().items()})
    for name,root in zip(("r2","r3","r4","r5a","r5b"),paths,strict=True):
        cfg = _read(root/"config.json")
        if name in ("r2","r4"):
            result = matrix.audit(root)
            if cfg["study"]!=name:
                raise ValueError("wrong study")
        elif name=="r3":
            result = host_run.audit(root)
            if cfg["model"] or cfg["split"]!="all" or cfg["hosts"]!=list(host_run.HOSTS):
                raise ValueError("requires paired offline host run")
        else:
            result = performance.audit(root)
        data = dict(config=cfg, report=result, manifest_sha=fingerprint(_read(root/"manifest.json")))
        (dest/(name+".json")).write_text(json.dumps(data,sort_keys=True,separators=(",",":"))+"\n",encoding="utf-8")
    _json(dest/"validator.json",dict(core=boundaries()["core_sha"],
          sources=source_files(["evals/"+s+".py" for s in ("reviewer","reviewer_plus","review_api","model_config",
              "experiment","provenance","hook_grid","lab/archive","lab/human","lab/contention")]
              +["config.example.toml"])))
    _json(dest/"manifest.json",_artifacts(dest))


def verify(root):
    if _artifacts(root)!=_read(root/"manifest.json"):
        raise ValueError("summary integrity")
    # This published archive predates profile pinning and V2. Never replace
    # the producer hashes with current ones or claim current-source parity.
    if fingerprint(_read(root/"manifest.json"))=="6fb52cbe30e481aff23fbeab4e9fe28afa01f9f9ab547fc68fad5d86e6c48aff":
        from ..release_lock import check_historical_core
        check_historical_core(_read(root/"validator.json")["core"])
        for k,v in suites().items():
            if _read(root/"suites.json")[k]["sha"]!=fingerprint(v):
                raise ValueError("historical case drift")
        print("Historical ba49ec9 archive and data verified against separate historical and release locks. Use that revision for producer code.")
        return
    for k,v in suites().items():
        if _read(root/"suites.json")[k]["sha"]!=fingerprint(v):
            raise ValueError("suite drift "+k)
    meta = _read(root/"validator.json")
    if meta["core"]!=boundaries()["core_sha"] or meta["sources"]!=source_files(list(meta["sources"])):
        raise ValueError("source drift")
    for name,source in (("r2",matrix.source("r2")),("r4",matrix.source("r4")),
                        ("r3",host_run.code()),("r5a",fingerprint(source_files(["evals/lab/performance.py"]))),
                        ("r5b",fingerprint(source_files(["evals/lab/performance.py"])))):
        cfg=_read(root/(name+".json"))["config"]
        if cfg.get("source",cfg.get("code"))!=source or cfg["core"]!=meta["core"]:
            raise ValueError("study drift")
    print("Verified summary files and current source/data fingerprints. Full regrading requires the run directories.")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("command",choices=("export","bundle","verify"))
    p.add_argument("directory",type=Path)
    p.add_argument("--runs",nargs=5,type=Path,metavar=("R2","R3","R4","R5A","R5B"))
    a=p.parse_args()
    if a.command=="export":
        export(a.directory)
    elif a.command=="bundle":
        if not a.runs:
            p.error("--runs is required for bundle")
        bundle(a.runs,a.directory)
        verify(a.directory)
    else:
        verify(a.directory)
