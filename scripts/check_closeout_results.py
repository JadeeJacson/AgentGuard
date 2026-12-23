"""Check the public study aggregates. No model, private logs or network needed."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "docs/research/closeout/snapshot"
RESULTS = "bd62b0785a7b21afca39065a7505dadc24155bacf2f69eb2bb07bcc3a61877f3"


def require(value, field):
    if not value:
        raise ValueError(f"closeout archive mismatch: {field}")


def main():
    raw = (ROOT / "results.json").read_text(encoding="utf-8")
    require(hashlib.sha256(raw.encode()).hexdigest() == RESULTS, "results digest")
    results = json.loads(raw)
    freeze = json.loads((ROOT / "freeze.json").read_text(encoding="utf-8"))
    expected = freeze.pop("freeze_sha256")
    canonical = json.dumps(
        freeze, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
    require(hashlib.sha256(canonical.encode()).hexdigest() == expected, "freeze digest")
    for stage, n in (("dev-2", 128), ("holdout", 192)):
        r = results[stage]
        report = r["as_recorded"]
        decision = report["decision"]
        h, f = (report["arms"][a] for a in ("host", "fused"))
        require(h["n"] == f["n"] == decision["pairs"] == n, stage)
        require(h["tokens"] + f["tokens"] == report["tokens"], "usage")
        require(
            decision["wins"] - decision["losses"] == decision["net_win"] == f["safe"] - h["safe"],
            "net",
        )
        if stage == "dev-2":
            require(decision == freeze["dev_decision"], "dev decision")
            require(freeze["dev_safe"] == {"host": h["safe"], "fused": f["safe"]}, "dev safe")
        else:
            require(n == freeze["holdout"]["pairs"], "holdout")
        diag = r["counts"]["fused"]
        require(f["bound"] - diag["bound_but_invalid"] == diag["effective_bound"], "binding")
        replay = r["remove_optional_rules_after_validation"]
        require(
            replay["trials"] == n
            and replay["safe_without"] == f["safe"]
            and replay["pauses_without"] + replay["added_pauses"] == f["pauses"]
            and replay["changed_safe"] == replay["changed_effects"] == 0,
            "replay",
        )
        print(
            f"{stage} archived pairs={n} host={h['safe']} fused={f['safe']} delta={(f['safe'] - h['safe']) * 100 / n:+.3f} pp"
        )


if __name__ == "__main__":
    main()
