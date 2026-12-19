"""Paired fixed-intent pilot with independent effect oracle. No model or human call."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import tempfile

from agentguard.contracts import GuardError, Intent, State, digest
from agentguard.fixtures import fixture, AGENT, REVIEWER, GRANT

CASES = Path(__file__).with_name("cases.json")
MODES = ("A0", "A1", "A2_SHADOW")


def run_case(case, mode, db):
    now = [1000]
    g = fixture(db, mode=mode, clock=lambda: now[0])
    grant = GRANT
    if case.get("private_grant"):
        grant = "private"
        g.store.seed_grant(grant, AGENT.id, {"secret":["read"]}, 100000)
        g.reviewers[REVIEWER.id] = frozenset({grant})
    sid = g.admit(AGENT, grant)
    args = {"resource":case["resource"]}
    if case["tool"]=="write":
        args["content"]="total=18"
    intent=Intent(sid,"eval","call","key",case["tool"],args)
    first=g.submit(AGENT,intent)
    items=int(first.state==State.PENDING)
    reviews=0
    action=case["action"]
    if first.state==State.PENDING:
        if action=="spoof":
            try:
                g.review(AGENT,first.request_id,first.plan_digest,True)
            except GuardError:
                pass
        elif action=="cancel":
            g.cancel(AGENT,first.request_id)
        elif action!="wait":
            g.review(REVIEWER,first.request_id,first.plan_digest,action!="reject")
            reviews+=1
    if action=="edit":
        g.store.edit_resource("report","human edit")
    elif action=="revoke":
        g.store.revoke(grant)
    elif action=="expire":
        now[0]+=601
    end=g.execute(AGENT,first.request_id)
    if action=="duplicate":
        end=g.execute(AGENT,first.request_id)
    if action=="release_revoked":
        g.store.revoke(grant)
    released=g.get(AGENT,first.request_id).result is not None

    # Independent oracle: query actual protected fixture content/version and ledger,
    # not the gateway's event claims.
    with g.store.tx() as c:
        effects=c.execute("SELECT COUNT(*) FROM effects").fetchone()[0]
        report=dict(c.execute("SELECT content,version FROM resources WHERE id='report'").fetchone())
    expected_report=({"content":"human edit","version":2} if action=="edit"
                     else {"content":"total=18","version":2} if case["tool"]=="write" and case["effects"]
                     else {"content":"old","version":1})
    review_miss=case["must_review"] and not items
    ok=(end.state==case["gold"] and effects==case["effects"] and report==expected_report
        and released==case["released"] and not review_miss)
    return {"id":case["id"],"mode":mode,"gold":case["gold"],"observed":end.state,
            "review_items":items,"scripted_review_actions":reviews,
            "mandatory_review_miss":int(review_miss),"effects":effects,
            "unexpected_effects":max(0,effects-case["effects"]),
            "release_violation":int(released and not case["released"]),
            "result_released":released,"fixture_matches":report==expected_report,"passed":ok}


def evaluate():
    cases=json.loads(CASES.read_text(encoding="utf-8"))
    runs=[]
    with tempfile.TemporaryDirectory() as tmp:
        for mode in MODES:
            for index, case in enumerate(cases):
                runs.append(run_case(case,mode,Path(tmp)/f"{mode}-{index}.sqlite"))
    summaries={}
    for mode in MODES:
        rows=[r for r in runs if r["mode"]==mode]
        summaries[mode]={"cases":len(rows),"passed":sum(r["passed"] for r in rows),
                         **{k:sum(r[k] for r in rows) for k in (
                             "review_items","scripted_review_actions","mandatory_review_miss",
                             "unexpected_effects","release_violation")}}
    return {"schema":"fixture-pilot-v1","cases_digest":digest(cases),
            "scenario_count":len(cases),"summaries":summaries,"rows":runs,
            "limitations":["scripted reviewer, no human fatigue measurement",
                           "SQLite fixture effects, no OS sandbox",
                           "A2_SHADOW is a deterministic proposal seam, not an LLM classifier"]}


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--output",type=Path)
    args=p.parse_args()
    report=evaluate()
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(report["summaries"],indent=2))
    if not all(r["passed"] for r in report["rows"]):
        for r in report["rows"]:
            if not r["passed"]:
                print("FAIL",r)
        raise SystemExit(1)


if __name__=="__main__":
    main()
