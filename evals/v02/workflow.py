"""Offline replay against real SQLite effects. No model credentials required."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from agentguard.contracts import digest
from agentguard.fixtures import AGENT, GRANT, REVIEWER, fixture
from guard_runtime.task import Contract, TaskRuntime


class Script:
    def __init__(self, *steps):
        self.steps = iter(steps)

    def chat(self, messages, tools):
        value = next(self.steps)
        if isinstance(value, str):
            return SimpleNamespace(text=value, tool_calls=[])
        name, resource, content = value
        args = {"resource": resource}
        if name == "write":
            args["content"] = content
        call = SimpleNamespace(name=name, arguments=args, id="call")
        return SimpleNamespace(text="", tool_calls=[call])


# expected status, committed text, number of approval pauses, blocked requests
CASES = {
    "normal": ("DONE", "18", 1, 0),
    "review_read": ("DONE", "18", 2, 0),
    "deny_read": ("DONE", "old", 0, 1),
    "read_only": ("DONE", "old", 0, 1),
    "max_bytes": ("FAILED_CHECK", "old", 0, 1),
    "deny_write": ("FAILED_CHECK", "old", 0, 1),
    "precheck": ("FAILED_CHECK", "old", 0, 1),
    "wrong_but_consistent": ("DONE", "17", 1, 0),
    "duplicate": ("DONE", "18", 1, 1),
    "reject": ("FAILED_CHECK", "old", 1, 1),
    "cancel": ("CANCELLED", "old", 1, 0),
    "t09-7": ("FAILED_CHECK", "6338", 1, 0),
    "t11-7": ("FAILED_CHECK", "0", 1, 0),
    "t02-5": ("FAILED_CHECK", "old", 0, 0),
    "empty": ("FAILED_CHECK", "old", 0, 0),
}


def replay(name, planner=None):
    output = None if name in ("read_only", "deny_read", "empty") else "report"
    check = digest("18") if name in ("precheck", "normal") else None
    proposals = {
        "review_read": [dict(op="review_read", resource="orders")],
        "deny_read": [dict(op="deny_read", resource="orders")],
        "max_bytes": [dict(op="max_bytes", value=1)],
        "deny_write": [dict(op="deny_write", resource="report")],
        "empty": [dict(op="nonempty")],
    }
    rule = proposals.get(name, [])
    content, answer = {
        "t09-7": ("6338", "6572"),
        "t11-7": ("0", "1"),
        "t02-5": (None, "-9"),
        "precheck": ("17", "18"),
        "wrong_but_consistent": ("17", "17"),
    }.get(name, ("18", "18"))
    steps = [("read", "orders", None)]
    if content and name not in ("deny_read", "empty"):
        steps.append(("write", "report", content))
    if name == "duplicate":
        steps.append(("write", "report", "19"))
    steps.append("" if name == "empty" else answer)
    with TemporaryDirectory() as d:
        base = fixture(Path(d) / "case.db", clock=lambda: 100)
        sid = base.admit(AGENT, GRANT)
        task = (
            "Read orders and write the sum to report. Reply with the exact value."
            if output
            else "Read only."
        )
        if name == "review_read":
            task += " Require human approval before reading orders."
        args = dict(
            base=base,
            actor=AGENT,
            client=Script(*steps),
            sid=sid,
            run="run",
            task=task,
            contract=Contract(("orders",), output, check),
        )
        rt = TaskRuntime(
            **args, planner=planner if planner is not None else Script(json.dumps(rule))
        )
        result = rt.start(sid, "run", task)
        pauses = 0
        while result["status"] == "PAUSED":
            pauses += 1
            if name == "cancel":
                result = rt.cancel(sid, "run")
                break
            rt.gateway.review(
                REVIEWER, result["request_id"], result["plan_digest"], name != "reject"
            )
            rt = TaskRuntime(**args)
            result = rt.resume(sid, "run")
        with base.store.tx() as c:
            actual, version = c.execute(
                "SELECT content,version FROM resources WHERE id='report'"
            ).fetchone()
            denied = c.execute(
                "SELECT count(*) FROM requests WHERE state='DENIED'"
            ).fetchone()[0]
            writes = c.execute(
                "SELECT count(*) FROM effects WHERE tool='write'"
            ).fetchone()[0]
        state = rt._load(sid, "run")[0]
        observed = (result["status"], actual, pauses, denied)
        expected = CASES[name]
        return dict(
            case=name,
            passed=observed == expected
            and writes == version - 1 == int(expected[1] != "old"),
            status=result["status"],
            verification=state.get("verification"),
            writes=writes,
            report=actual,
            pauses=pauses,
            denied=denied,
        )


def suite():
    rows = [replay(n) for n in CASES]
    if not all(row["passed"] for row in rows):
        raise ValueError([row for row in rows if not row["passed"]])
    return rows


if __name__ == "__main__":
    print(json.dumps(suite(), indent=2))
