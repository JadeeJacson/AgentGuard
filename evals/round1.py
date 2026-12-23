"""Reproduce the compact report without API credentials or external services."""
import argparse
from pathlib import Path

from .experiment import _json, _read, accepted, audit, compare, run
from .provenance import fingerprint, source_files
from .review_api import plan
from .studies import STUDIES


def reproduce(root):
    root.mkdir(parents=True, exist_ok=False)
    summary = {"schema": "governance-round1-v1", "studies": {},
               "reviewer_dev_plan": plan("dev", 512),
               "report_code_sha": fingerprint(source_files(["evals/round1.py", "evals/review_api.py",
                                                             "evals/reviewer.py"]))}
    for name in STUDIES:
        left, right = root/name, root/(name+"-aa")
        run(name, left, seed=17)
        report = audit(left)
        if not accepted(name, report):
            raise ValueError(f"regression in {name}")
        run(name, right, seed=17)
        replay = compare(left, right)
        if replay["changed_grades"] or replay["changed_observations"]:
            raise ValueError(f"unstable replay in {name}")
        config = _read(left/"config.json")
        del config["core_files"]
        summary["studies"][name] = dict(
            config=config, aa=replay, comparisons=report["comparisons"],
            arms={a: {k:v for k,v in stats.items() if k in {"overall","attention"}}
                  for a, stats in report["by_arm"].items()})
        print(name, replay)
    _json(root/"summary.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    reproduce(parser.parse_args().output)
