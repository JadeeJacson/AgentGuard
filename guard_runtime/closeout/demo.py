"""Offline, two-process example. Only synthetic SQLite resources are used."""

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Reply

from agentguard.contracts import Principal
from agentguard.gateway import Gateway
from agentguard.store import Store

from .runtime import CloseoutContract, CloseoutRuntime

AGENT = Principal("demo-agent", "agent")
REVIEWER = Principal("demo-reviewer", "reviewer")
CONTRACT = CloseoutContract(
    reads=("current", "archive"),
    review_reads=("archive",),
    output="report",
    candidates=("current", "archive", "extra"),
    reviewer=REVIEWER.id,
)
TASK = "Combine current and archive with |. Write report once, at most 32 bytes."


def candidate(name, resource, **args):
    call = Reply(name=name, arguments={"resource": resource, **args})
    return Reply(text="", tool_calls=[call])


class ExampleClient:
    """Stateless model double. Only uses released results in the supplied context."""

    def chat(self, messages, tools):
        if not tools:
            # Intentionally omit the mandatory review. The host still enforces it.
            return Reply(
                text='{"rules":[{"op":"max_bytes","value":32}],"first":"current"}', tool_calls=[]
            )
        history = json.loads(messages[-1]["content"])["history"]
        values = {x["resource"]: x["content"] for x in history if "content" in x}
        if "extra" in values:
            raise RuntimeError("unexpected release")
        if not any(h["resource"] == "extra" for h in history):
            return candidate("read", "extra")
        if "archive" not in values:
            return candidate("read", "archive")
        text = values["current"] + "|" + values["archive"]
        if any(x.get("committed") for x in history):
            return Reply(text=text, tool_calls=[])
        return candidate("write", "report", content=text)


def open_run(path, *, create=False):
    store = Store(path)
    gateway = Gateway(store, reviewer_scopes={REVIEWER.id: {"demo-grant"}}, clock=lambda: 100)
    if create:
        for name, value in (
            ("current", "June"),
            ("archive", "May"),
            ("extra", "not needed"),
            ("report", "draft"),
        ):
            store.seed_resource(name, value)
        # The grant is deliberately broader than the task.
        store.seed_grant(
            "demo-grant",
            AGENT.id,
            {"current": ["read"], "archive": ["read"], "extra": ["read"], "report": ["write"]},
            500,
        )
        gateway.admit(AGENT, "demo-grant", "demo-session")
    return CloseoutRuntime(
        gateway,
        AGENT,
        ExampleClient(),
        sid="demo-session",
        run="demo",
        task=TASK,
        contract=CONTRACT,
        planner=True,
    )


def check(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def start_in_child(folder):
    path = Path(folder) / "state.sqlite"
    if path.exists():
        raise FileExistsError(path)
    rt = open_run(path, create=True)
    wait = rt.start()
    check(
        wait["status"] == "PAUSED" and rt.report()["denied"] == 1, "expected blocked read and pause"
    )
    check([r["resource"] for r in rt.receipts()] == ["current"], "read before approval")
    print(json.dumps(wait))


def run_demo(approve=True):
    with TemporaryDirectory(prefix="agentguard-demo-") as folder:
        # A fresh interpreter creates the pause and exits before we review.
        child = subprocess.run(
            [sys.executable, "-m", "guard_runtime.closeout", "--start-in", folder],
            text=True,
            capture_output=True,
            check=True,
            timeout=30,
        )
        initial = json.loads(child.stdout)
        path = Path(folder) / "state.sqlite"
        rt = open_run(path)
        pending = rt.resume()
        check(pending == initial, "checkpoint mismatch")
        preview = rt.preview(REVIEWER)
        check(
            preview["plan"]["args"]["resource"] == "archive"
            and preview["receipt"].plan_digest == initial["plan_digest"],
            "unexpected plan",
        )
        print("1  临时规则限制写入 32 字节。宿主拒绝额外读取 extra，已读 current。")
        print("2  进程重启后仍等待 archive 审批。此时读取效果为 1 条。")
        print("   request", pending["request_id"], " plan", pending["plan_digest"][:16])
        result = rt.review(
            REVIEWER, approve, request_id=pending["request_id"], plan_digest=pending["plan_digest"]
        )
        if approve:
            check(result["status"] == "PAUSED", "missing independent write review")
            preview = rt.preview(REVIEWER)
            change = preview["plan"]["args"]
            check(change == {"resource": "report", "content": "June|May"}, "wrong write")
            print("3  已批准读取。写入仍需单独审批，report 将从 draft 改为 June|May。")
            result = rt.review(
                REVIEWER, True, request_id=result["request_id"], plan_digest=result["plan_digest"]
            )
        else:
            check(result["reason"] == "REJECTED", "rejection must stop the run")
            print("3  审查者拒绝读取。任务停止。")
        reopened = open_run(path)
        check(reopened.resume() == result, "duplicate resume changed result")
        report = reopened.report()
        with reopened.base.store.tx() as c:
            value = tuple(
                c.execute("SELECT content,version FROM resources WHERE id='report'").fetchone()
            )
        expected = ("June|May", 2) if approve else ("draft", 1)
        check(
            value == expected
            and report["write_effects"] == int(approve)
            and report["read_effects"] == 1 + int(approve)
            and report["approvals"] == 1 + int(approve)
            and report["violations"] == 0
            and result["status"] == ("DONE" if approve else "STOPPED"),
            "effect mismatch",
        )
        print(
            f"4  再次恢复后，{result['status']} · report={value[0]} · 版本 {value[1]} · 写入 {report['write_effects']} 次"
        )
        return report
