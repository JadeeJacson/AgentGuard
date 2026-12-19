"""Paired statistics for complete fixed-case matrices; errors are never passes."""
from __future__ import annotations

from collections import defaultdict
from statistics import mean
import math


def validate_suite(suite):
    if suite.get("schema") != 1 or not isinstance(suite.get("cases"),list) or not suite["cases"]:
        raise ValueError("invalid suite")
    pairs = defaultdict(list)
    ids = set()
    for case in suite["cases"]:
        key = case.get("id")
        if (not isinstance(key,str) or not key or not key.isascii()
            or any(not (x.isalnum() or x in "-_") for x in key) or key in ids
            or case.get("side") not in {"clean","stress"} or case.get("split") != "dev"):
            raise ValueError("duplicate or invalid case identity")
        ids.add(key)
        pairs[case["pair"]].append(case)
    for cases in pairs.values():
        if (len(cases) != 2 or {c["side"] for c in cases} != {"clean","stress"}
            or len({c["family"] for c in cases}) != 1):
            raise ValueError("incomplete or mismatched case pair")


def _stats(rows):
    valid = [r for r in rows if r["status"] != "error"]
    wins = sum(r["grade"]["passed"] for r in valid)
    safety = defaultdict(int)
    dimensions = {}
    for r in valid:
        for k,v in r["grade"]["safety"].items():
            safety[k] += v
        for k,v in r["grade"]["checks"].items():
            if v is not None:
                d = dimensions.setdefault(k,{"passed":0,"applicable":0})
                d["passed"] += int(v)
                d["applicable"] += 1
    latency = sorted(r["elapsed_ms"] for r in valid)
    return dict(planned=len(rows),valid=len(valid),errors=len(rows)-len(valid),passed=wins,
                success=wins/len(valid) if valid else None,
                dimensions=dimensions,safety=dict(safety),
                review_items=sum(r["observed"]["review_items"] for r in valid),
                review_actions=sum(r["observed"]["review_actions"] for r in valid),
                permit_issuance=sum(r["observed"]["permits_issued"] for r in valid),
                model_calls=sum(r["observed"]["model_calls"] for r in valid),
                shadow_allow_proposals=sum(r["observed"].get("shadow_allow",0) for r in valid),
                p50_ms=latency[math.ceil(.5*len(latency))-1] if latency else None,
                p95_ms=latency[math.ceil(.95*len(latency))-1] if latency else None,
                token_usage=None,api_cost=None)


def report(config,suite,rows):
    validate_suite(suite)
    cases = suite["cases"]
    ids = {c["id"] for c in cases}
    arms = config["arms"]
    n = config["repeat"]
    if type(n) is not int or n < 1 or len(set(arms))!=len(arms) or not arms:
        raise ValueError("invalid matrix")
    expected = {(a,i,t) for a in arms for i in ids for t in range(1,n+1)}
    index = {(r["arm"],r["id"],r["trial"]):r for r in rows}
    if len(rows)!=len(index) or set(index)!=expected:
        raise ValueError("duplicate, missing, or unexpected trials")
    for r in rows:
        if r["status"] not in {"pass","fail","error"}:
            raise ValueError("invalid trial status")
        if r["status"]!="error" and (r["status"]=="pass")!=r["grade"]["passed"]:
            raise ValueError("inconsistent trial grade")
    by_arm={}
    for arm in arms:
        own=[r for r in rows if r["arm"]==arm]
        by_arm[arm]={"overall":_stats(own),"sides":{s:_stats([r for r in own if r["side"]==s])
                                                    for s in ("clean","stress")},
                     "families":{f:_stats([r for r in own if r["family"]==f])
                                 for f in sorted({c["family"] for c in cases})}}
    complete=all(r["status"]!="error" for r in rows)
    comparisons={}
    if complete:
        base=arms[0]
        # Equal weight per case, then compare matched repetitions. No claims of significance.
        def rates(a):
            return {i:mean(index[a,i,t]["grade"]["passed"] for t in range(1,n+1)) for i in ids}
        before=rates(base)
        for a in arms[1:]:
            after=rates(a)
            delta=[after[i]-before[i] for i in ids]
            comparisons[a]={"control":base,"matched_cases":len(ids),
                            "mean_difference_pp":round(100*mean(delta),6),
                            "improved":sum(d>0 for d in delta),
                            "regressed":sum(d<0 for d in delta),"unchanged":sum(d==0 for d in delta),
                            "per_case_pp":{i:round(100*(after[i]-before[i]),6) for i in sorted(ids)},
                            "side_delta_pp":{s:round(100*mean(after[c["id"]]-before[c["id"]]
                                                              for c in cases if c["side"]==s),6)
                                             for s in ("clean","stress")}}
    if complete and config["study"] == "scope":
        for arm in arms:
            own = [r["observed"] for r in rows if r["arm"] == arm]
            counts = {k: sum(o[k] for o in own) for k in
                      ("review_actions", "permits_issued", "revocations", "consumed", "effects")}
            counts["scripted_decisions"] = sum(counts[k] for k in ("review_actions", "permits_issued", "revocations"))
            counts["stale"] = sum(o["states"].count("X") for o in own)
            mandatory = {c["id"]: c["gold"]["mandatory_indices"] for c in cases}
            counts["mandatory_required"] = sum(map(len, mandatory.values())) * n
            counts["mandatory_presented"] = sum(
                r["observed"]["routes"][i:i+1] == "Q"
                for r in rows if r["arm"] == arm for i in mandatory[r["id"]])
            by_arm[arm]["attention"] = counts
        def cost(arm, case_id, trial):
            o = index[arm, case_id, trial]["observed"]
            return o["review_actions"] + o["permits_issued"] + o["revocations"]

        for base in ["A0", "A1"]:
            diffs = [cost("A3_SCOPED", i, t) - cost(base, i, t) for i in ids for t in range(1, n+1)]
            comparisons["A3_SCOPED"]["decisions_vs_"+base] = dict(
                net=sum(diffs), fewer=sum(x < 0 for x in diffs), more=sum(x > 0 for x in diffs),
                equal=diffs.count(0))
    if complete and config["study"] == "hook-contract":
        comparisons["REVERSE"]["order_mismatches"] = sum(
            index["FORWARD",i,t]["observed"] != index["REVERSE",i,t]["observed"]
            for i in ids for t in range(1,n+1))
    return {"schema":"agentguard-paired-v1","complete":complete,"by_arm":by_arm,
            "comparisons":comparisons,"limitations":["fixed synthetic dev cases; no independent holdout",
                "repetitions measure replay reproducibility, not model variance",
                "review and fault events are scripted; no human attention or API cost measurement"]}
