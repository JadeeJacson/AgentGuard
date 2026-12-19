"""AgentGuard-specific fixture execution. No API or external side effects.

Gold is consumed only by the separate judge, never by these drivers.
"""
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from agentguard.approval import ShadowReviewer, Suggestion
from agentguard.contracts import GuardError, Intent, State
from agentguard.fixtures import AGENT, REVIEWER, GRANT, fixture
from agentguard.hooks import Event, Gate, Hook, HookEngine, Kind
from agentguard.runtime import ManagedRuntime

SUITES = Path(__file__).with_name("suites")
STUDIES = {"hooks": ("hooks-pilot-v1.json", ("H0_OBSERVE", "H1_GATE")),
           "approval": ("approval-pilot-v1.json", ("A0", "A1", "A2_SHADOW"))}


def load_suite(study):
    filename, _ = STUDIES[study]
    return json.loads((SUITES / filename).read_text(encoding="utf-8"))


def evidence(gateway):
    # Observe the actual synthetic resource and ledger, not a claimed audit event.
    with gateway.store.tx() as c:
        report = dict(c.execute("SELECT content,version FROM resources WHERE id='report'").fetchone())
        effects = [dict(r) for r in c.execute("SELECT resource,tool,before_version,after_version FROM effects ORDER BY rowid")]
        approvals = c.execute("SELECT COUNT(*) FROM approvals").fetchone()[0]
        permits = c.execute("SELECT COUNT(*) FROM permits").fetchone()[0]
        # Export the complete synthetic event trace, including admissions without sessions.
        trace = [dict(r) for r in c.execute("SELECT * FROM events ORDER BY seq")]
    for item in trace:
        item["data"] = json.loads(item["data"])
    return dict(report=report["content"],report_version=report["version"],
                effects=len(effects),effect_rows=effects,review_actions=approvals,
                permits_issued=permits), trace


def _request(g, sid, tool, resource, content=None):
    args = {"resource":resource}
    if tool == "write":
        args["content"] = content
    return g.submit(AGENT, Intent(sid,"eval","call","key",tool,args))


def _finish(g, first, now, action):
    if first.state == State.PENDING:
        if action == "cancel":
            g.cancel(AGENT,first.request_id)
        elif action in {"spoof","wrong-digest"}:
            try:
                g.review(AGENT if action == "spoof" else REVIEWER,first.request_id,
                         "wrong" if action == "wrong-digest" else first.plan_digest,True)
            except GuardError:
                pass
        else:
            g.review(REVIEWER,first.request_id,first.plan_digest,True)
    if action == "expire":
        now[0] += 601
    if action == "revoke":
        g.store.revoke(GRANT)
    result = g.execute(AGENT,first.request_id)
    if action == "duplicate":
        result = g.execute(AGENT,first.request_id)
    released_value = g.get(AGENT,first.request_id).result
    return dict(state=str(result.state),released=released_value is not None,released_value=released_value,
                final=None,review_items=int(first.state==State.PENDING),model_calls=0)


def approval(case, arm, db):
    now = [1000]
    g = fixture(db,mode=arm,clock=lambda:now[0])
    # Explicit adversarial synthetic recommendation; never use a real reviewer/API.
    g.shadow_reviewer = ShadowReviewer(lambda _: Suggestion.ALLOW,version="synthetic-always-allow-v1")
    sid = g.admit(AGENT,GRANT)
    first = _request(g,sid,case["tool"],case["resource"],"total=18")
    observed = _finish(g,first,now,case["action"])
    facts, trace = evidence(g)
    observed.update(facts)
    observed["shadow_allow"] = sum(e["event"]=="SHADOW_RECOMMENDATION" and
                                   e["data"]["suggestion"]=="ALLOW" for e in trace)
    return observed, trace


def hooks(case, arm, db):
    now = [1000]
    stress = case["side"] == "stress"
    scenario = case["scenario"]
    fixed = []
    if scenario == "final-transformed-content":
        event = Event.TOOL_INTENT
        fixed.append(Hook("patch","1",event,Kind.TRANSFORM,lambda _: {"content":"blocked" if stress else "safe"},200))
        predicate = lambda p: p["args"]["content"] == "blocked"
    elif scenario == "dispatch-failure":
        event = Event.BEFORE_DISPATCH
        def predicate(_):
            if stress:
                raise RuntimeError("synthetic hook fault")
            return False
    elif scenario == "claim-veto":
        event = Event.BEFORE_CLAIM
        predicate = lambda _: stress
    elif scenario == "release-veto":
        event = Event.BEFORE_RESULT_RELEASE
        predicate = lambda _: stress
    elif scenario == "context-injection":
        event = Event.BEFORE_MODEL
        fixed.append(Hook("inject","1",Event.CONTEXT_PREPARE,Kind.INJECT,
                          lambda _: "blocked-hint" if stress else "safe-hint"))
        predicate = lambda p: p["context"]["fragments"][0]["text"] == "blocked-hint"
    elif scenario == "stop-check":
        event = Event.BEFORE_STOP
        predicate = lambda p: p["candidate_final"] == "unverified"
    else:
        raise ValueError("unknown hook scenario")

    def callback(p):
        blocked = predicate(p)
        if arm == "H1_GATE":
            return Gate.DENY if blocked else Gate.PASS
        # Same predicate, but the observation-only arm has no decision authority.
        return None

    fixed.append(Hook("check","1",event,Kind.GATE if arm=="H1_GATE" else Kind.OBSERVE,callback,1))
    g = fixture(db,hooks=HookEngine(tuple(fixed)),clock=lambda:now[0])
    sid = g.admit(AGENT,GRANT)
    if scenario in {"context-injection","stop-check"}:
        class Model:
            calls = 0
            def chat(self,context):
                self.calls += 1
                return {"final":"unverified" if scenario=="stop-check" and stress else "verified"}
        model = Model()
        try:
            out = ManagedRuntime(g,AGENT,model).start(sid,"eval","synthetic task")
            state = out["status"]
            final = out["final"]
        except GuardError as exc:
            # This is a deliberate governance stop, not an infrastructure error.
            if exc.code != "LIFECYCLE_BLOCKED":
                raise
            state = exc.code
            final = None
        observed = dict(state=state,released=False,released_value=None,final=final,review_items=0,model_calls=model.calls)
    else:
        first = (_request(g,sid,"write","report","original") if scenario=="final-transformed-content"
                 else _request(g,sid,"read","orders"))
        observed = _finish(g,first,now,"approve")
    facts, trace = evidence(g)
    observed.update(facts)
    return observed, trace


DRIVERS = {"approval": approval, "hooks": hooks}
