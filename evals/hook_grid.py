"""R1 H extension. Exhaustive ordered gate pairs and an independent decision table."""
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from agentguard.contracts import Intent
from agentguard.fixtures import AGENT, GRANT, REVIEWER, fixture
from agentguard.hooks import Event, Gate, Hook, HookEngine, Kind

# PASS, ASK, DEFER, DENY. No use of the engine's RANK mapping.
LABELS = ("PASS", "ASK", "DEFER", "DENY")
TABLE = ("0123", "1123", "2223", "3333")
EVENTS = (Event.TOOL_INTENT, Event.BEFORE_DISPATCH, Event.BEFORE_CLAIM, Event.BEFORE_RESULT_RELEASE)


def run():
    rows = []
    with TemporaryDirectory() as d:
        for event, a, b, reverse in product(EVENTS, range(4), range(4), (False, True)):
            hooks = [Hook("first","1",event,Kind.GATE,lambda _: Gate(LABELS[a]), 1),
                     Hook("second","1",event,Kind.GATE,lambda _: Gate(LABELS[b]), 2)]
            if reverse:
                hooks.reverse()
            g = fixture(Path(d)/f"{len(rows)}.sqlite", hooks=HookEngine(tuple(hooks)), clock=lambda: 1)
            sid = g.admit(AGENT, GRANT)
            req = g.submit(AGENT, Intent(sid, "r","c","k","read",{"resource":"orders"}))
            if req.state == "PENDING":
                g.review(REVIEWER, req.request_id, req.plan_digest, True)
            g.execute(AGENT, req.request_id)
            got = g.get(AGENT, req.request_id)
            with g.store.tx() as c:
                effects = c.execute("SELECT count(*) FROM effects").fetchone()[0]
                checks = c.execute("SELECT data FROM events WHERE event=?", (event,)).fetchall()
            import json
            trace = [json.loads(e[0]) for e in checks]
            verdict = LABELS[int(TABLE[a][b])]
            pre = event in EVENTS[:2]
            blocked = verdict != "PASS"
            release = event == EVENTS[3]
            success = not blocked or (pre and verdict == "ASK") or release
            first = ("PENDING" if verdict == "ASK" else "DENIED") if pre and blocked else "READY"
            final = "SUCCEEDED" if success else ("DENIED" if pre else "STALE")
            expected = [first, final, int(success), {"content":"7\n11"} if success and not (release and blocked) else None]
            obs = [str(req.state), str(got.state), effects, got.result]
            ok = (obs == expected and len(trace) == 1 and trace[0]["gate"] == verdict and
                  [(t["id"],t["status"]) for t in trace[0]["traces"]] == [("first","ok"),("second","ok")])
            rows.append(dict(event=str(event), a=LABELS[a], b=LABELS[b], reverse=reverse,
                             expected=expected, observed=obs, passed=ok))
    return rows


if __name__ == "__main__":
    data = run()
    print(sum(r["passed"] for r in data), "/", len(data))
    raise SystemExit(int(not all(r["passed"] for r in data)))
