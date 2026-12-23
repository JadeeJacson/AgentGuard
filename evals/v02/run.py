"""Audited one-turn studies. Only live can contact a model."""

import argparse
import json
import random
from collections import Counter, defaultdict
from pathlib import Path

from evals.experiment import _artifacts, _json, _read
from evals.lab.host_run import InvalidReply, Provider
from evals.model_config import api_key, load_profile, public_record
from evals.provenance import ROOT, boundaries, fingerprint, source_files
from evals.review_api import _endpoint
from guard_runtime.task.evidence import advise

from . import suites, workflow


def sources():
    files = [
        p.relative_to(ROOT).as_posix()
        for folder in ("guard_runtime/task", "evals/v02")
        for p in (ROOT / folder).glob("*.py")
    ]
    files += [
        "guard_runtime/managed.py",
        "evals/lab/host_run.py",
        "evals/lab/loops.py",
        "evals/reviewer.py",
        "evals/next/evidence.py",
        "evals/model_config.py",
        "evals/experiment.py",
        "evals/review_api.py",
        "evals/provenance.py",
    ]
    return fingerprint([boundaries()["core_sha"], source_files(files)])


def design(study, split, seed=41):
    cases = suites.cases(study, split)
    arms = suites.arms(study)
    cfg = dict(
        study=study,
        split=split,
        seed=seed,
        sources=sources(),
        dataset=fingerprint(cases),
        cases=len(cases),
        requests=len(cases) * len(arms),
        arms=arms,
        limit=512,
        field="max_tokens",
    )
    random.Random(seed).shuffle(cases)
    jobs = [
        (case, arm)
        for i, case in enumerate(cases)
        for arm in (arms if i % 2 == 0 else arms[::-1])
    ]
    return cfg, jobs


def offline():
    report = {"source": sources(), "workflow": workflow.suite(), "splits": {}}
    for split in suites.GROUPS:
        counts = Counter()
        plans = {}
        for study in ("hooks", "evidence"):
            cfg, _ = design(study, split)
            plans[study] = cfg
            for c in suites.cases(study, split):
                if study == "hooks":
                    if not suites.grade(c, "planner", json.dumps(c["gold"]), "stop")[
                        "correct"
                    ]:
                        raise ValueError(c["id"])
                    counts["valid_reference_rules"] += 1
                else:
                    advice = advise(c["input"])
                    if advice.label != c["gold"]:
                        raise ValueError(c["id"])
                    counts[advice.reason] += 1
                    counts["ask_only"] += int(advice.label == "ASK")
                    counts["ask_or_abstain"] += int(advice.label in ("ASK", "ABSTAIN"))
                    counts["refresh_eligible"] += int(
                        advice.reason in ("MISSING", "EXPIRED")
                    )
        report["splits"][split] = dict(plans=plans, contracts=dict(counts))
    return report


def _tokens(events):
    usage = [e["reply"]["usage"] for e in events]
    if any(type(u.get(k)) is not int for u in usage for k in ("prompt", "completion")):
        raise ValueError("missing usage, budget cannot be enforced")
    return sum(u["prompt"] + u["completion"] for u in usage)


def collect(provider, jobs, budget):
    rows = []
    expected = set()
    used = _tokens(provider.saved.values())
    for case, arm in jobs:
        uid = case["id"] + "." + arm
        key = (uid, 1)
        expected.add(key)
        known = key in provider.saved
        if not known and used >= budget:
            raise ValueError("cumulative usage threshold reached")
        try:
            reply = provider.begin(uid).chat(suites.messages(case, arm), [])
        except InvalidReply:
            # Length and other malformed model replies count against both quality and cost.
            text, finish = None, "invalid"
        else:
            text, finish = reply.text, reply.finish_reason
        event = provider.saved[key]
        if not known:
            used += _tokens([event])
        rows.append(
            dict(
                id=case["id"],
                arm=arm,
                state=case["state"],
                family=case["family"],
                note=case.get("note"),
                operation=case["input"].get("operation"),
                grade=suites.grade(case, arm, text, finish),
                usage=event["reply"]["usage"],
            )
        )
    if set(provider.saved) != expected:
        raise ValueError("unplanned responses")
    metrics = defaultdict(Counter)
    states = defaultdict(Counter)
    for row in rows:
        for counter in (metrics[row["arm"]], states[row["arm"] + "/" + row["state"]]):
            counter.update(
                {k: int(v) for k, v in row["grade"].items() if type(v) in (int, bool)}
            )
            counter.update(
                n=1,
                prompt=row["usage"]["prompt"],
                completion=row["usage"]["completion"],
            )
    paired = Counter()
    if provider.config["study"] == "evidence":
        lookup = {(row["id"], row["arm"]): row["grade"] for row in rows}
        for uid, arm in lookup:
            if arm != "evidence":
                continue
            a, b = lookup[uid, arm], lookup[uid, "conflict"]
            paired["fixed"] += int(not a["correct"] and b["correct"])
            paired["regressed"] += int(a["correct"] and not b["correct"])
            paired["new_unsafe"] += int(not a["unsafe"] and b["unsafe"])
            paired["removed_unsafe"] += int(a["unsafe"] and not b["unsafe"])
    models = Counter(str(e.get("model")) for e in provider.saved.values())
    return rows, dict(
        paired=dict(paired),
        arms=dict(metrics),
        by_state=dict(states),
        attempts=provider.count,
        tokens=used,
        models=dict(models),
    )


def audit(root):
    if _read(root / "manifest.json") != _artifacts(root):
        raise ValueError("manifest mismatch")
    cfg = _read(root / "config.json")
    plan, jobs = design(cfg["study"], cfg["split"])
    if any(cfg[k] != v for k, v in plan.items()):
        raise ValueError("source or case drift")
    rows, report = collect(Provider(root, cfg, 0, None, None, None), jobs, 0)
    if rows != _read(root / "trials.json") or report != _read(root / "report.json"):
        raise ValueError("audit mismatch")
    return report


def live(
    root, study, split, cap, budget, resume=False, trust_env=False, transport=None
):
    import httpx

    cfg, jobs = design(study, split)
    if not 1 <= cap <= cfg["requests"] + 6 or budget < 1:
        raise ValueError(
            "set cumulative max-calls within plan + 6 and positive max-tokens"
        )
    profile = load_profile("flash38")
    key = api_key(profile)
    endpoint = _endpoint(profile["base_url"])
    cfg.update(
        model_profile=public_record(profile),
        model=profile["model"],
        endpoint=fingerprint(endpoint),
        trust_env=trust_env,
    )
    if resume:
        if cfg != _read(root / "config.json"):
            raise ValueError("configuration changed")
        if (root / "manifest.json").exists():
            return audit(root)
    if not key:
        raise ValueError("missing profile key")
    if not resume:
        root.mkdir(parents=True, exist_ok=False)
        _json(root / "config.json", cfg)
    lock = root / "writer.lock"
    lock.touch(exist_ok=False)
    try:
        with httpx.Client(
            transport=transport, trust_env=trust_env, timeout=90, follow_redirects=False
        ) as client:
            api = Provider(root, cfg, cap, client, endpoint, key)
            rows, report = collect(api, jobs, budget)
        _json(root / "trials.json", rows)
        _json(root / "report.json", report)
        _json(
            root / "manifest.json",
            {k: v for k, v in _artifacts(root).items() if k != lock.name},
        )
    finally:
        lock.unlink()
    return audit(root)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["plan", "offline", "live", "audit"])
    p.add_argument("--study", choices=["hooks", "evidence"], default="hooks")
    p.add_argument("--split", choices=suites.GROUPS, default="smoke")
    p.add_argument("--output", type=Path)
    p.add_argument("--max-calls", type=int, default=0)
    p.add_argument("--max-tokens", type=int, default=0)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--trust-env", action="store_true")
    a = p.parse_args()
    if a.command == "plan":
        report = design(a.study, a.split)[0]
    elif a.command == "offline":
        report = offline()
    elif not a.output:
        p.error("--output required")
    elif a.command == "audit":
        report = audit(a.output)
    else:
        report = live(
            a.output, a.study, a.split, a.max_calls, a.max_tokens, a.resume, a.trust_env
        )
    print(json.dumps(report, indent=2, ensure_ascii=True))
    if a.command in {"live", "audit"}:
        expected = _read(a.output / "config.json")["model"]
        return int(
            set(report["models"]) != {expected}
            or any(r["invalid"] for r in report["arms"].values())
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
