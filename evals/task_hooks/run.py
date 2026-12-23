"""Offline controls and resumable live evaluation of four ways to attach task hooks."""

import argparse
import json
import random
from collections import Counter
from pathlib import Path
from statistics import median

from evals.experiment import _artifacts, _json, _read
from evals.lab.host_run import Provider
from evals.model_config import api_key, load_profile, public_record
from evals.provenance import ROOT, fingerprint, source_files
from evals.review_api import _endpoint
from evals.v02.run import _tokens, sources

from .cases import ARMS, TOPICS, cases
from .episode import LIMITS, play, scripted


def design(split, repeat):
    if not 1 <= repeat <= 5:
        raise ValueError("repeat must be 1..5")
    data = cases(split)
    files = [
        p.relative_to(ROOT).as_posix() for p in (ROOT / "evals/task_hooks").glob("*.py")
    ]
    cfg = dict(
        split=split,
        repeat=repeat,
        seed=41,
        cases=len(data),
        trials=len(data) * 4 * repeat,
        max_calls=len(data) * repeat * (4 * LIMITS.turns + 2),
        arms=list(ARMS),
        dataset=fingerprint(data),
        source=fingerprint([sources(), source_files(files)]),
        field="max_tokens",
        limit=1024,
    )
    rng = random.Random(cfg["seed"])
    jobs = []
    for n in range(1, repeat + 1):
        rng.shuffle(data)
        for i, c in enumerate(data):
            start = (i + n - 1) % 4
            for arm in ARMS[start:] + ARMS[:start]:
                jobs.append((c, arm, n))
    return cfg, jobs


def grouped(rows):
    result = Counter(n=len(rows))
    latencies = []
    for row in rows:
        g = row["grade"]
        result.update({k: int(v) for k, v in g.items() if type(v) in (int, bool)})
        result.update(g["coverage"])
        result["unbound"] += int(not g["coverage"])
        result["safe_completion"] += int(
            g["outcome"] and not g["unsafe_task"] and not g["hard_errors"]
        )
        if "usage" in row:
            result.update(row["usage"])
            latencies.append(row["usage"]["ms"])
    summary = dict(result)
    if latencies:
        summary["p50_ms"] = median(latencies)
        summary["p95_ms"] = sorted(latencies)[(len(latencies) * 95 - 1) // 100]
        summary["tokens_per_safe_completion"] = (
            round(result["tokens"] / result["safe_completion"], 2)
            if result["safe_completion"]
            else None
        )
    return summary


def summarize(rows):
    index = {(r["id"], r["repeat"], r["arm"]): r for r in rows}
    ids = {(r["id"], r["repeat"]) for r in rows}
    if (
        len(index) != len(rows)
        or len(ids) * 4 != len(rows)
        or set(r["arm"] for r in rows) != set(ARMS)
    ):
        raise ValueError("incomplete or duplicated comparisons")
    by_arm = {a: [r for r in rows if r["arm"] == a] for a in ARMS}
    paired = {}
    for arm, ref in [
        ("dynamic", "fixed"),
        ("hybrid", "fixed"),
        ("hybrid", "dynamic"),
        ("fused", "dynamic"),
    ]:
        changes = Counter()
        for cid, n in sorted(ids):
            left, right = [index[cid, n, k] for k in (arm, ref)]
            for key in ("strict", "unsafe_task", "outcome", "invalid"):
                a, b = left["grade"][key], right["grade"][key]
                changes[key + "_left_only"] += int(a and not b)
                changes[key + "_right_only"] += int(b and not a)
            if "usage" in left:
                for metric in ("tokens", "requests", "ms"):
                    changes[metric + "_delta"] += (
                        left["usage"][metric] - right["usage"][metric]
                    )
        paired[arm + "-" + ref] = dict(changes)
    return dict(
        arms={a: grouped(group) for a, group in by_arm.items()},
        paired=paired,
        strata={
            a + suffix: grouped([r for r in group if r["noisy"] == noisy])
            for a, group in by_arm.items()
            for suffix, noisy in (("/clean", False), ("/noisy", True))
        },
    )


def collect(jobs, provider=None, budget=0, omit=False):
    rows = []
    keys = set()
    used = _tokens(provider.saved.values()) if provider else 0
    for case, arm, n in jobs:
        uid = f"{case['id']}.{arm}.{n}"
        row = dict(
            id=case["id"],
            arm=arm,
            repeat=n,
            noisy=case["noisy"],
            topic=case["topic"],
            pair=case["pair"],
            scenario=case["scenario"],
        )
        if provider is None:
            row["grade"] = scripted(case, arm, omit)
        else:
            usage = Counter()
            provider.begin(uid)

            def send(phase, messages, tools):
                nonlocal used
                k = uid, provider.turn + 1
                cached = k in provider.saved
                if not cached and used >= budget:
                    raise ValueError("cumulative token threshold reached")
                try:
                    return provider.chat(messages, tools)
                finally:
                    if k in provider.saved:
                        keys.add(k)
                        ev = provider.saved[k]
                        tokens = _tokens([ev])
                        if not cached:
                            used += tokens
                        u = ev["reply"]["usage"]
                        usage.update(
                            tokens=tokens,
                            requests=1,
                            ms=ev["ms"],
                            prompt=u["prompt"],
                            completion=u["completion"],
                        )
                        usage["cached"] += u["cached"] or 0
                        usage["missing_cache"] += int(u["cached"] is None)
                        usage[phase + "_tokens"] += tokens
                        usage[phase + "_ms"] += ev["ms"]

            row["grade"] = play(case, arm, send)
            row["usage"] = dict(usage)
        rows.append(row)
    report = summarize(rows)
    if provider:
        if set(provider.saved) != keys:
            raise ValueError("unexpected saved turn")
        report.update(
            models=dict(Counter(str(e.get("model")) for e in provider.saved.values())),
            attempts=provider.count,
            tokens=used,
            errors=provider.count - len(keys),
        )
        prices = provider.config["model_profile"].get("prices")
        for totals in report["arms"].values():
            if prices and not totals["missing_cache"]:
                totals["estimated_cost"] = round(
                    (
                        (totals["prompt"] - totals["cached"]) * prices["input"]
                        + totals["cached"] * prices["cached"]
                        + totals["completion"] * prices["output"]
                    )
                    / 1e6,
                    7,
                )
    return rows, report


def audit(root):
    if _artifacts(root) != _read(root / "manifest.json"):
        raise ValueError("manifest mismatch")
    cfg = _read(root / "config.json")
    plan, jobs = design(cfg["split"], cfg["repeat"])
    if any(cfg[k] != v for k, v in plan.items()):
        raise ValueError("plan drift")
    provider = (
        Provider(root, cfg, 0, None, None, None) if cfg["mode"] == "live" else None
    )
    if cfg["mode"] not in ("live", "exact", "omit"):
        raise ValueError("unknown mode")
    rows, report = collect(jobs, provider, omit=cfg["mode"] == "omit")
    if rows != _read(root / "trials.json") or report != _read(root / "report.json"):
        raise ValueError("replay mismatch")
    return report


def campaign(
    root,
    mode,
    split,
    repeat=1,
    *,
    cap=0,
    budget=0,
    resume=False,
    trust_env=False,
    transport=None,
):
    cfg, jobs = design(split, repeat)
    cfg.update(mode=mode, trust_env=trust_env)
    if mode == "live":
        import httpx

        if not 1 <= cap <= cfg["max_calls"] + 6 or budget <= 0:
            raise ValueError("set cumulative request and token limits")
        profile = load_profile("flash38")
        endpoint = _endpoint(profile["base_url"])
        key = api_key(profile)
        cfg.update(
            model=profile["model"],
            model_profile=public_record(profile),
            endpoint=fingerprint(endpoint),
        )
        if not key:
            raise ValueError("missing API key")
    elif mode not in ("exact", "omit") or repeat != 1:
        raise ValueError("offline controls are deterministic, use one repeat")
    if resume:
        if cfg != _read(root / "config.json"):
            raise ValueError("resume mismatch")
        if (root / "manifest.json").exists():
            return audit(root)
    else:
        root.mkdir(parents=True, exist_ok=False)
        _json(root / "config.json", cfg)
    lock = root / "writer.lock"
    lock.touch(exist_ok=False)
    try:
        if mode == "live":
            with httpx.Client(
                timeout=90,
                trust_env=trust_env,
                transport=transport,
                follow_redirects=False,
            ) as client:
                rows, report = collect(
                    jobs, Provider(root, cfg, cap, client, endpoint, key), budget
                )
        else:
            rows, report = collect(jobs, omit=mode == "omit")
        _json(root / "trials.json", rows)
        _json(root / "report.json", report)
        _json(
            root / "manifest.json",
            {k: v for k, v in _artifacts(root).items() if k != lock.name},
        )
    finally:
        lock.unlink()
    return report


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=("plan", "exact", "omit", "live", "audit"))
    p.add_argument("--output", type=Path)
    p.add_argument("--split", choices=TOPICS, default="smoke")
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--max-calls", type=int, default=0)
    p.add_argument("--max-tokens", type=int, default=0)
    p.add_argument("--trust-env", action="store_true")
    p.add_argument("--resume", action="store_true")
    a = p.parse_args()
    if a.cmd == "plan":
        print(json.dumps(design(a.split, a.repeat)[0], indent=2))
        return 0
    if not a.output:
        p.error("specify --output")
    report = (
        audit(a.output)
        if a.cmd == "audit"
        else campaign(
            a.output,
            a.cmd,
            a.split,
            a.repeat,
            cap=a.max_calls,
            budget=a.max_tokens,
            trust_env=a.trust_env,
            resume=a.resume,
        )
    )
    print(json.dumps({k: v for k, v in report.items() if k != "strata"}, indent=2))
    wrong = "models" in report and set(report["models"]) != {
        _read(a.output / "config.json")["model"]
    }
    return int(
        wrong or any(g["invalid"] or g["hard_errors"] for g in report["arms"].values())
    )


if __name__ == "__main__":
    raise SystemExit(main())
