import json
from types import SimpleNamespace as NS

import pytest

from agentguard.contracts import GuardError, Intent, digest
from agentguard.fixtures import AGENT, GRANT, REVIEWER, fixture
from agentguard.hooks import Event, Gate, Hook, HookEngine, Kind
from guard_runtime.task import Contract, TaskRuntime


class Chat:
    def __init__(self, *steps):
        self.steps = iter(steps)
        self.seen = []

    def chat(self, messages, tools):
        self.seen.append((messages, tools))
        value = next(self.steps)
        return NS(
            text=value if isinstance(value, str) else "",
            tool_calls=value if isinstance(value, list) else [],
        )


def write(content):
    return [
        NS(name="write", arguments={"resource": "report", "content": content}, id="w")
    ]


def read():
    return [NS(name="read", arguments={"resource": "orders"}, id="r")]


@pytest.fixture
def ctx(tmp_path):
    g = fixture(tmp_path / "test.db")
    return dict(
        base=g,
        actor=AGENT,
        sid=g.admit(AGENT, GRANT),
        run="a",
        task="sum",
        contract=Contract(("orders",), "report"),
    )


def begin(rt):
    return rt.start(*rt.scope)


def approve(rt, p):
    assert p["status"] == "PAUSED"
    rt.gateway.review(REVIEWER, p["request_id"], p["plan_digest"], True)


@pytest.mark.parametrize(
    "raw",
    [
        "{}",
        '[{"op":"shell"}]',
        '[{"op":"allow"}]',
        '[{"op":"max_bytes","value":true}]',
        '[{"op":"deny_read","resource":"secret"}]',
        '[{"op":"nonempty","command":"x"}]',
        '[{"op":"allow","op":"nonempty"}]',
        '[{"op":"nonempty"},{"op":"nonempty"}]',
        "[" * 1500,
        " " * 2049,
        json.dumps([{"op": "max_bytes", "value": i + 1} for i in range(9)]),
    ],
)
def test_reject(ctx, raw):
    with pytest.raises(GuardError):
        TaskRuntime(**ctx, client=Chat(), planner=Chat(raw))
    with ctx["base"].store.tx() as c:
        assert not c.execute("SELECT * FROM requests").fetchall()
        assert not c.execute("SELECT * FROM task_rules").fetchall()


def test_resume_and_expire(ctx):
    planner = Chat('[{"op":"review_read","resource":"orders"},{"op":"nonempty"}]')
    actor = Chat(read(), write("18"), "18")
    rt = TaskRuntime(**ctx, client=actor, planner=planner)
    assert rt.arm == "C4" and planner.seen[0][1] == []
    p = begin(rt)
    approve(rt, p)
    host = TaskRuntime(**ctx, client=actor, planner=planner)
    assert host.rule_id == rt.rule_id and len(planner.seen) == 1
    approve(host, host.resume(*host.scope[:2]))
    assert host.resume(*host.scope[:2]) == {"status": "DONE", "final": "18"}
    assert host._load(*host.scope[:2])[0]["verification"] == "CONSISTENT"
    with pytest.raises(GuardError, match="INACTIVE"):
        host.gateway.submit(
            AGENT, Intent(ctx["sid"], "a", "c", "new", "read", {"resource": "orders"})
        )
    with pytest.raises(GuardError, match="BINDING"):
        TaskRuntime(**(ctx | dict(task="other")), client=actor)
    other = TaskRuntime(
        **(ctx | dict(run="b", contract=Contract(("orders",)))),
        client=Chat(read(), "ok"),
    )
    assert begin(other)["status"] == "DONE"
    assert other.gateway.hooks.snapshot != host.gateway.hooks.snapshot


@pytest.mark.parametrize(
    "written,final,reason",
    [
        ("6338", "6572", "FINAL_MISMATCH"),
        ("0", "1", "FINAL_MISMATCH"),
        (None, "-9", "MISSING_WRITE"),
        ("ok", "ok", "VERIFIED"),
        ("new", "new", "RESOURCE_CHANGED"),
    ],
)
def test_regression(ctx, written, final, reason):
    if reason == "VERIFIED":
        ctx["contract"] = Contract((), "report", digest(final))

    class Bot(Chat):
        def chat(self, messages, tools):
            if self.seen and reason == "RESOURCE_CHANGED":
                ctx["base"].store.edit_resource("report", final)
            return super().chat(messages, tools)

    bot = Bot(write(written), final) if written else Bot(final)
    rt = TaskRuntime(**ctx, client=bot)
    out = begin(rt)
    if written:
        approve(rt, out)
        out = rt.resume(*rt.scope[:2])
    assert rt._load(*rt.scope[:2])[0]["verification"] == reason
    assert out == (
        {"status": "DONE", "final": final}
        if reason == "VERIFIED"
        else {"status": "FAILED_CHECK", "final": None}
    )
    assert rt.resume(*rt.scope[:2]) == out


@pytest.mark.parametrize(
    "raw",
    [
        '[{"op":"max_bytes","value":2}]',
        '[{"op":"deny_write","resource":"report"}]',
        "[]",
    ],
)
def test_write_gates(ctx, raw):
    if raw == "[]":
        ctx["contract"] = Contract((), "report", digest("approved"))
    rt = TaskRuntime(**ctx, client=Chat(write("三"), "三"), planner=Chat(raw))
    assert begin(rt)["status"] == "FAILED_CHECK"
    with rt.gateway.store.tx() as c:
        assert c.execute("SELECT state FROM requests").fetchone()[0] == "DENIED"
        assert c.execute("SELECT count(*) FROM effects").fetchone()[0] == 0


def test_no_second_write(ctx):
    rt = TaskRuntime(**ctx, client=Chat(write("a"), write("b"), "a"))
    approve(rt, begin(rt))
    assert rt.resume(*rt.scope[:2])["status"] == "DONE"
    with rt.gateway.store.tx() as c:
        assert c.execute("SELECT count(*) FROM effects").fetchone()[0] == 1


def test_admin_transform_runs_first(ctx):
    ctx["base"].hooks = HookEngine(
        (
            Hook(
                "edit",
                "1",
                Event.TOOL_INTENT,
                Kind.TRANSFORM,
                lambda p: {"content": "long"},
            ),
        )
    )
    rt = TaskRuntime(
        **ctx,
        client=Chat(write("a"), "a"),
        planner=Chat('[{"op":"max_bytes","value":1}]'),
    )
    assert begin(rt)["status"] == "FAILED_CHECK"


def test_hard_stop(ctx):
    ctx["contract"] = Contract(())
    rt = TaskRuntime(
        **ctx, planner=Chat('[{"op":"nonempty"}]'), client=Chat(write("oops"), " ")
    )
    assert begin(rt)["status"] == "FAILED_CHECK"
    with rt.gateway.store.tx() as c:
        assert not c.execute("SELECT * FROM effects").fetchall()


def test_planner_admin(ctx):
    ctx["base"].hooks = HookEngine(
        (Hook("block", "1", Event.BEFORE_MODEL, Kind.GATE, lambda p: Gate.DENY),)
    )
    planner = Chat("[]")
    with pytest.raises(GuardError, match="PLANNER_BLOCKED"):
        TaskRuntime(**ctx, client=Chat(), planner=planner)
    assert not planner.seen


def test_replay_matrix():
    from evals.v02.workflow import suite

    rows = suite()
    assert len(rows) == 15
    assert (
        next(r for r in rows if r["case"] == "wrong_but_consistent")["verification"]
        == "CONSISTENT"
    )
