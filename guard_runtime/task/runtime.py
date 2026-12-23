"""One trusted host driver per run. No changes to the frozen V2 loop or gateway."""

import json
from dataclasses import asdict, replace

from agentguard.contracts import GuardError, canonical, digest, ident
from agentguard.gateway import Gateway
from agentguard.hooks import Event, Gate, Hook, HookEngine, Kind
from guard_runtime.managed import DONE, Limits, ManagedRuntimeV2

from .rules import Contract, parse, propose

DEFAULT_LIMITS = Limits()


def _compile(admin, contract, rules, version):
    # Preserve transform-before-gate order, including trusted admin transforms.
    byte_limit = min((value for op, value in rules if op == "max_bytes"), default=None)

    def intent(p):
        args = p["args"]
        target = args["resource"]
        if p["tool"] == "read":
            if target not in contract.reads or ("deny_read", target) in rules:
                return Gate.DENY
            return Gate.ASK if ("review_read", target) in rules else Gate.PASS
        if (
            p["tool"] != "write"
            or target != contract.output
            or ("deny_write", target) in rules
        ):
            return Gate.DENY
        if (
            contract.expected_digest
            and digest(args["content"]) != contract.expected_digest
        ):
            return Gate.DENY
        if byte_limit is not None and len(args["content"].encode()) > byte_limit:
            return Gate.DENY
        return Gate.PASS

    def stop(p):
        if ("nonempty", None) in rules and not p["candidate_final"].strip():
            return Gate.DENY
        return Gate.PASS

    hooks = [
        *admin._hooks,
        Hook("task.intent", version, Event.TOOL_INTENT, Kind.GATE, intent),
    ]
    if ("nonempty", None) in rules:
        hooks.append(Hook("task.stop", version, Event.BEFORE_STOP, Kind.GATE, stop))
    return HookEngine(tuple(hooks))


def _effects(c, sid, run):
    return c.execute(
        """SELECT q.plan,q.plan_hash,q.state,e.resource,e.after_version,
        r.version,r.content FROM effects e JOIN requests q ON q.id=e.request_id
        JOIN resources r ON r.id=e.resource WHERE q.session_id=? AND e.tool='write'
        AND json_extract(q.plan,'$.run_id')=?""",
        (sid, run),
    ).fetchall()


class _BoundGateway(Gateway):
    """Private adapter. Never install task hooks on a shared gateway."""

    def __init__(self, base, sid, run, engine):
        super().__init__(
            base.store,
            base.policy,
            engine,
            reviewer_scopes=base.reviewers,
            clock=base.clock,
            shadow_reviewer=base.shadow_reviewer,
        )
        self.sid, self.run = sid, run
        self.base = base
        self.admin_snapshot = base.hooks.snapshot

    def _session(self, c, actor, sid, *, live=True):
        if sid != self.sid:
            raise GuardError("TASK_SCOPE")
        if (
            self.base.hooks.snapshot != self.admin_snapshot
            or self.base.policy.version != self.policy.version
        ):
            raise GuardError("ADMIN_CHANGED")
        return super()._session(c, actor, sid, live=live)

    def submit(self, actor, intent):
        if intent.run_id != self.run:
            raise GuardError("TASK_SCOPE")
        return super().submit(actor, intent)

    def _hook(self, c, event, payload, sid=None, rid=None):
        if event in (Event.TOOL_INTENT, Event.BEFORE_CLAIM):
            row = c.execute(
                "SELECT data FROM checkpoints WHERE session_id=? AND run_id=?",
                (self.sid, self.run),
            ).fetchone()
            if not row or json.loads(row[0])["status"] in DONE:
                raise GuardError("TASK_INACTIVE")
        outcome = super()._hook(c, event, payload, sid, rid)
        if (
            event == Event.TOOL_INTENT
            and payload["tool"] == "write"
            and _effects(c, sid, self.run)
        ):
            self.store.event(
                c,
                self.clock(),
                "TASK_WRITE_ALREADY_COMMITTED",
                {"run": self.run},
                sid,
                rid,
            )
            return replace(outcome, gate=Gate.DENY)
        return outcome


def _verify(c, sid, run, contract, final, snapshot):
    rows = _effects(c, sid, run)
    if not contract.output:
        return "UNEXPECTED_WRITE" if rows else "READ_ONLY"
    if not rows:
        return "MISSING_WRITE"
    if len(rows) != 1:
        return "MULTIPLE_WRITES"
    row = rows[0]
    plan = json.loads(row["plan"])
    if (
        digest(plan) != row["plan_hash"]
        or plan["hook_version"] != snapshot
        or row["state"] != "SUCCEEDED"
        or plan["tool"] != "write"
        or row["resource"] != contract.output
        or plan["args"]["resource"] != contract.output
        or plan["resource_version"] + 1 != row["after_version"]
    ):
        return "PLAN_MISMATCH"
    if (
        row["after_version"] != row["version"]
        or row["content"] != plan["args"]["content"]
    ):
        return "RESOURCE_CHANGED"
    if contract.expected_digest and digest(row["content"]) != contract.expected_digest:
        return "CONTENT_MISMATCH"
    if row["content"] != final:
        return "FINAL_MISMATCH"
    return "VERIFIED" if contract.expected_digest else "CONSISTENT"


class TaskRuntime(ManagedRuntimeV2):
    """Construct again with the same binding after a pause. Only the first bind plans."""

    def __init__(
        self,
        base,
        actor,
        client,
        *,
        sid,
        run,
        task,
        contract,
        planner=None,
        limits=DEFAULT_LIMITS,
        stopped=lambda: False,
    ):
        ident(sid)
        ident(run)
        if type(contract) is not Contract:
            raise GuardError("INVALID_CONTRACT")
        if type(base) is not Gateway or type(base.hooks) is not HookEngine:
            raise GuardError("UNSUPPORTED_ADMIN")
        if not isinstance(task, str) or not task or len(task.encode()) > 4096:
            raise GuardError("INVALID_TASK")
        admin = (base.hooks.snapshot, base.policy.version)
        binding = digest(
            [
                "task-v1",
                sid,
                run,
                task,
                asdict(contract),
                base.hooks.snapshot,
                base.policy.version,
                asdict(limits),
            ]
        )
        with base.store.tx() as c:
            base._session(c, actor, sid)
            c.execute("""CREATE TABLE IF NOT EXISTS task_rules(
            sid TEXT, run TEXT, binding TEXT NOT NULL, proposal TEXT NOT NULL,
            PRIMARY KEY(sid,run))""")
            old = c.execute(
                "SELECT * FROM task_rules WHERE sid=? AND run=?", (sid, run)
            ).fetchone()
            if old and old["binding"] != binding:
                raise GuardError("TASK_BINDING_CHANGED")
            if (
                not old
                and c.execute(
                    "SELECT 1 FROM checkpoints WHERE session_id=? AND run_id=?",
                    (sid, run),
                ).fetchone()
            ):
                raise GuardError("RUN_CONFLICT")
        raw = (
            old["proposal"]
            if old
            else propose(base, actor, sid, run, task, contract, planner)
        )
        if admin != (base.hooks.snapshot, base.policy.version):
            raise GuardError("ADMIN_CHANGED")
        rules = parse(raw, contract)
        self.rule_id = digest([binding, rules])
        engine = _compile(base.hooks, contract, rules, self.rule_id)
        self.contract = contract
        self.scope = (sid, run, task)
        super().__init__(
            _BoundGateway(base, sid, run, engine),
            actor,
            client,
            arm="C4",
            limits=limits,
            stopped=stopped,
        )
        self.profile = digest([self.profile, engine.snapshot])
        if not old:
            with base.store.tx() as c:
                base._session(c, actor, sid)
                if not c.execute(
                    "INSERT OR IGNORE INTO task_rules VALUES(?,?,?,?)",
                    (sid, run, binding, raw),
                ).rowcount:
                    raise GuardError("TASK_BIND_RACE")
                base.store.event(
                    c,
                    base.clock(),
                    "TASK_RULES_BOUND",
                    dict(
                        run=run,
                        rule_id=self.rule_id,
                        operations=[op for op, _ in rules],
                    ),
                    sid,
                )

    def start(self, sid, run, task):
        if (sid, run, task) != self.scope:
            raise GuardError("TASK_SCOPE")
        return super().start(sid, run, task)

    def _load(self, sid, run):
        if (sid, run) != self.scope[:2]:
            raise GuardError("TASK_SCOPE")
        return super()._load(sid, run)

    def _stop(self, sid, run, d, v, status, final=None):
        if status != "DONE":
            return super()._stop(sid, run, d, v, status, final)
        g = self.gateway
        # Check the committed effect and commit the terminal checkpoint under one lock.
        with g.store.tx() as c:
            g._session(c, self.actor, sid)
            reason = _verify(c, sid, run, self.contract, final, g.hooks.snapshot)
            if reason not in ("READ_ONLY", "CONSISTENT", "VERIFIED"):
                status, final = "FAILED_CHECK", None
            d.update(
                status=status,
                final=final,
                pending=None,
                batch=[],
                receipts=[],
                verification=reason,
            )
            if (
                c.execute(
                    """UPDATE checkpoints SET data=?,version=version+1
                        WHERE session_id=? AND run_id=? AND version=?""",
                    (canonical(d), sid, run, v),
                ).rowcount
                != 1
            ):
                raise GuardError("CHECKPOINT_CONFLICT")
            g.store.event(
                c,
                g.clock(),
                "TASK_VERIFICATION",
                dict(run=run, reason=reason, rule_id=self.rule_id),
                sid,
            )
        g.lifecycle(self.actor, sid, Event.RUN_STOP, {"run_id": run, "status": status})
        return dict(status=status, final=final)
