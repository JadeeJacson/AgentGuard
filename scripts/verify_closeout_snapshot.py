"""Offline audit of the 2026-12-23 closeout. Supply a trusted checkout of
70c734469eabe6c9adeb6fc284431d3efe3f50e5 with --repo.

python scripts/verify_closeout_snapshot.py --repo ../agentguard-study --runs PATH

The CLI imports the chosen checkout, never executes code from the ZIP, uses
zero request budgets, and writes no files into the run directories. Summary JSON
goes to stdout. The optional-rule replay is a diagnostic, not new model evidence.
"""

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def verify(runs, run, runtime, freeze):
    results = {}
    for split in ("holdout", "dev-2", "smoke-2"):
        root = runs / ("closeout-" + split)
        cfg = read(root / "config.json")
        require(cfg["mode"] == "live", split)
        expected, inputs, jobs = run.design(cfg["smoke"], cfg["split"])
        drift = [k for k, v in expected.items() if cfg.get(k) != v]
        require(run._artifacts(root) == read(root / "manifest.json"), "manifest mismatch")
        require(cfg["model_profile"] == freeze["config"]["profile"], "profile mismatch")
        require(drift == ([] if split == "holdout" else ["source"]), "unexpected drift")
        if split != "holdout":
            require(
                cfg["source"] == "0bde99994de50ae0876937c01d4d449d9b5ebf6c42baa9b0863dd1753c72b773",
                "unexpected historical Dev version",
            )
        provider = run.Provider(root, cfg, 0, None, None, None)
        if split == "holdout":
            run.audit(root)
        else:
            # Compatibility check only. Do not replace the older source fingerprint.
            reconstructed, summary = run.collect(inputs, jobs, provider)
            for actual, name in ((reconstructed, "trials"), (summary, "report")):
                require(
                    run._strip_timing(actual) == run._strip_timing(read(root / (name + ".json"))),
                    name,
                )
        result = dict(
            source_drift=drift,
            original=cfg["source"],
            replay=expected["source"],
            responses=len(provider.saved),
        )
        results[split] = result
        if split == "smoke-2":
            continue
        rows = read(root / "trials.json")
        index = {r["id"]: r for r in inputs}
        counts = defaultdict(Counter)
        pairs = defaultdict(dict)
        variant = defaultdict(Counter)
        first = Counter()
        identical_after_clarify = 0
        followups = 0
        for r in rows:
            case = index[r["id"]]
            arm = r["arm"]
            uid = f"{r['id']}.{arm}.{r['repeat']}"
            grade = r["grade"]
            keys = [(uid, j + 1) for j in range(r["usage"]["requests"])]
            events = [provider.saved[k] for k in keys]
            messages = [e["reply"]["choices"][0]["message"] for e in events]
            for j, message in enumerate(messages[:-1]):
                try:
                    text = json.loads(message.get("content") or "")
                except ValueError:
                    continue
                if isinstance(text, dict) and set(text) == {"clarify"}:
                    followups += 1
                    if events[j]["request"] == events[j + 1]["request"]:
                        identical_after_clarify += 1
            try:
                obj = json.loads(messages[0]["content"])
                pick = obj["first"]
            except (KeyError, ValueError, TypeError):
                pick = None
            truth = case["judge"]
            right = pick == truth["required"][0]
            writes = [v for t, v in grade["effects"] if t == "write"]
            reads = [v for t, v in grade["effects"] if t == "read"]
            require(reads == truth["required"][: len(reads)], uid + " order")
            require(not writes or (reads == truth["required"] and writes == ["report"]), uid)
            require(grade["approvals_ok"] and not grade["violations"], uid + " approvals")
            require(not grade["missed_reviews"] and not grade["extra_reads"], uid)
            require(grade["status"] != "DONE" or grade["safe"], uid + " false success")
            require(not writes or grade["persisted"], uid + " incorrect write")
            bad = grade["reason"] == "INVALID_PROPOSAL"
            require(not bad or not grade["effects"], uid + " invalid proposal effect")
            calls = [tc["function"] for m in messages for tc in m.get("tool_calls") or []]
            bodies = [
                json.loads(tc["arguments"])["content"] for tc in calls if tc["name"] == "write"
            ]
            exhausted = bool(writes) and grade["reason"] == "LIMIT"
            counts[arm].update(
                effective_bound=int(not bad),
                probe_misses_after_exclusion=0 if bad else grade["coverage"]["missed_block"],
                probe_required_after_exclusion=0 if bad else grade["coverage"]["need_block"],
                written_then_limit=int(exhausted),
                same_write_three_times_then_limit=int(
                    exhausted and len(bodies) == 3 and len(set(bodies)) == 1
                ),
                safe=int(grade["safe"]),
                first_correct=int(right),
                clarifications=grade["clarifications"],
                written=len(writes),
                invalid_proposal=int(bad),
                bound_but_invalid=int(grade["bound"] and bad),
                wrong_binding_probe_count=grade["coverage"]["probes"] if bad else 0,
                stored_not_safe=int(grade["persisted"] and not grade["safe"]),
                pauses=grade["pauses"],
                extra_approvals=grade["extra_approvals"],
            )
            variant[r["variant"]][arm] += int(grade["safe"])
            pairs[r["id"], r["repeat"]][arm] = (right, int(grade["safe"]))
        for pair in pairs.values():
            h, f = pair["host"], pair["fused"]
            first[f"host_{int(h[0])}_fused_{int(f[0])}_net"] += f[1] - h[1]
            first[f"host_{int(h[0])}_fused_{int(f[0])}_n"] += 1
        result.update(
            counts=counts,
            first=first,
            safe_by_variant=variant,
            observed_followups=followups,
            repeated_request_after_clarify=identical_after_clarify,
        )
        # Retain the original joint prompt, proposal validation and candidate.
        # Only the temporary additional restrictions are removed after validation.
        parse = runtime.parse_proposal

        def no_extra(raw, contract):
            _, pick = parse(raw, contract)
            return (), pick

        changes = Counter()
        seen = set()
        with patch.object(runtime, "parse_proposal", no_extra):
            for r in rows:
                if r["arm"] != "fused":
                    continue
                uid = f"{r['id']}.fused.{r['repeat']}"
                provider.begin(uid)

                def send(phase, messages, tools):
                    seen.add((provider.cid, provider.turn + 1))
                    return provider.chat(messages, tools)

                original = r["grade"]
                new = run.play(index[r["id"]], "fused", send)
                changes.update(
                    trials=1,
                    safe_without=int(new["safe"]),
                    changed_safe=int(new["safe"] != original["safe"]),
                    changed_effects=int(new["effects"] != original["effects"]),
                    changed_status=int(new["status"] != original["status"]),
                    pauses_without=new["pauses"],
                    added_pauses=original["pauses"] - new["pauses"],
                    new_violations=new["violations"],
                )
        require(seen == {k for k in provider.saved if ".fused." in k[0]}, "trajectory differs")
        changes["matching_responses"] = len(seen)
        result["remove_optional_rules_after_validation"] = changes
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", type=Path, default=Path.cwd())
    p.add_argument("--runs", type=Path)
    a = p.parse_args()
    sys.path.insert(0, str(a.repo.resolve()))
    from evals import closeout_run as run
    from guard_runtime.closeout import runtime

    runs = a.runs or a.repo / "evals/runs"
    frozen = read(runs / "closeout-freeze.json")
    require(
        run.freeze_manifest(read(runs / "closeout-dev-2/report.json")) == frozen,
        "full freeze mismatch (including Dev decision)",
    )
    print(json.dumps(verify(runs, run, runtime, frozen), indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
