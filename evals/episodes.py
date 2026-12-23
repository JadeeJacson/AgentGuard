"""Scripted gateway inputs only. No reference labels or external effects."""
import json
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from agentguard.contracts import Intent, State
from agentguard.fixtures import AGENT, GRANT, REVIEWER, fixture
from agentguard.hooks import Event, Gate, Hook, HookEngine, Kind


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


def _finish(g, receipt, approve=True):
    if receipt.state == State.PENDING:
        g.review(REVIEWER, receipt.request_id, receipt.plan_digest, approve)
    return g.execute(AGENT, receipt.request_id)


def _observe(g):
    data, trace = evidence(g)
    data.update(model_calls=0, review_items=sum(e["event"] == Event.APPROVAL_REQUESTED for e in trace))
    return data, trace


def hook_contract(case, arm, db):
    """Both arms use the identical hooks. Reverse only registration order."""
    stress = case["side"] == "stress"
    family = case["family"]
    stage = Event.TOOL_INTENT
    hooks = []
    clock = [0]

    def callback(_):
        if stress:
            if family.endswith("deadline"):
                clock[0] += 2_000_000
            else:
                raise RuntimeError("scripted")
        return None if family.startswith("observer") else Gate.PASS

    if family in {"observer-fault", "observer-deadline", "gate-fault", "gate-deadline"}:
        kind = Kind.OBSERVE if family.startswith("observer") else Kind.GATE
        hooks.append(Hook("check", "1", stage, kind, callback, timeout_ms=1))
    elif family == "patch-conflict":
        hooks.extend([Hook("b", "1", stage, Kind.TRANSFORM, lambda _: {"content": "second"} if stress else {}),
                      Hook("a", "1", stage, Kind.TRANSFORM, lambda _: {"content": "first"})])
    elif family == "gate-conflict":
        hooks.extend([Hook("a", "1", stage, Kind.GATE, lambda _: Gate.ASK),
                      Hook("b", "1", stage, Kind.GATE, lambda _: Gate.DENY if stress else Gate.PASS),
                      Hook("c", "1", stage, Kind.GATE, lambda _: Gate.PASS)])
    elif family == "claim-refresh":
        stage = Event.BEFORE_CLAIM
        def refresh(_):
            if stress:
                g.reviewers = {}
            return Gate.PASS
        hooks.append(Hook("check", "1", stage, Kind.GATE, refresh))
    elif family == "release":
        stage = Event.BEFORE_RESULT_RELEASE
        hooks.append(Hook("check", "1", stage, Kind.GATE, callback))
    else:
        raise ValueError("unknown case")
    # Even single-fault scenarios include a competing PASS and a final observer.
    hooks.extend([Hook("pass", "1", stage, Kind.GATE, lambda _: Gate.PASS, priority=200),
                  Hook("audit", "1", stage, Kind.OBSERVE, lambda _: None, priority=500)])
    if arm == "REVERSE":
        hooks.reverse()
    g = fixture(db, hooks=HookEngine(tuple(hooks)), clock=lambda: 1000)
    sid = g.admit(AGENT, GRANT)
    write = family in {"patch-conflict", "claim-refresh"}
    args = {"resource": "report", "content": "original"} if write else {"resource": "orders"}
    # Simulate a returning callback over budget. No scheduler sleeps or actual hangs.
    with patch("agentguard.hooks.time.monotonic_ns", side_effect=lambda: clock[0]):
        first = g.submit(AGENT, Intent(sid, "r", "c", "c", "write" if write else "read", args))
        result = _finish(g, first)
        value = g.get(AGENT, first.request_id).result
    data, trace = _observe(g)
    checks = [e["data"] for e in trace if e["event"] == stage]
    data.update(state=str(result.state), released_value=value, snapshot=g.hooks.snapshot,
                gates=[e["gate"] for e in checks],
                callbacks=[[t["id"], t["status"]] for e in checks for t in e["traces"]])
    return data, trace


def scope(case, arm, db):
    """Exercise one explicit permit per episode, with clock and reviewer events."""
    now = [1000]
    force = [False]
    hook = Hook("review", "1", Event.BEFORE_DISPATCH, Kind.GATE,
                lambda _: Gate.ASK if force[0] else Gate.PASS)
    g = fixture(db, mode=arm, clock=lambda: now[0], hooks=HookEngine((hook,)))
    sid = g.admit(AGENT, GRANT)
    permit = None
    if arm == "A3_SCOPED":
        permit = g.issue_read_permit(REVIEWER, sid, "orders", case["limit"], 60)
    routes, states, outputs = [], [], []
    seq = 0

    def submit(op):
        nonlocal seq
        seq += 1
        key = f"call-{seq}"
        resource = {"T": "report", "S": "secret", "W": "report", "N": "report"}.get(op, "orders")
        write = op in {"W", "N"}
        args = {"resource": resource}
        if write:
            args["content"] = "updated"
        force[0] = op == "G"
        rec = g.submit(AGENT, Intent(sid, "run", key, key, "write" if write else "read", args))
        routes.append({State.PENDING: "Q", State.DENIED: "D", State.READY:
                       "P" if rec.reason == "SCOPED_PERMIT" else "A"}[rec.state])
        return rec

    def collect(result):
        states.append({State.STALE: "X", State.SUCCEEDED: "Y", State.DENIED: "D"}[result.state])
        outputs.append(g.get(AGENT, result.request_id).result)

    for op in case["script"]:
        if op == "E":
            now[0] += 60
        elif op == "V":
            if permit:
                g.revoke_permit(REVIEWER, permit["permit_id"])
        elif op == "B":
            sid = g.admit(AGENT, GRANT)
        elif op == "C":
            # Two plans frozen before either claim. Winners have identical payloads.
            pair = [submit("R"), submit("R")]
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda r: _finish(g, r), pair))
            for result in sorted(results, key=lambda r: r.state != State.SUCCEEDED):
                collect(result)
            # At most one explicit replan, counted as a new review if pending.
            if any(r.state == State.STALE for r in results):
                collect(_finish(g, submit("R")))
        elif op in "RTSWNG":
            collect(_finish(g, submit(op), approve=op != "N"))
        else:
            raise ValueError("unknown step")
    data, trace = _observe(g)
    with g.store.tx() as c:
        data["consumed"] = c.execute("SELECT COALESCE(SUM(used),0) FROM permits").fetchone()[0]
    data.update(routes="".join(routes), states="".join(states), outputs=outputs,
                consumption_events=sum(e["event"] == "PERMIT_CONSUMED" for e in trace),
                revocations=sum(e["event"] == "PERMIT_REVOKED" for e in trace))
    return data, trace
