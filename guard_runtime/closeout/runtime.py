"""Task-bound host adapter (ADRs 0023–0025). Offline, scripted-model friendly.

Incremental namespace only: the frozen gateway, ManagedRuntimeV2 and the
v0.2 task runtime are reused unchanged. Authority stays with Gateway;
this driver adds a trusted task contract (ordered reads, must-review
targets, unique output), a persisted clarification state separate from
approval pause, bounded planner proposals bound before the first read,
and terminal verification against persisted effect receipts.
"""

import json
from dataclasses import asdict
from typing import Any
from sqlite3 import Connection

from agentguard.adapters.mini_model import TOOLS
from agentguard.contracts import (
    GuardError,
    Intent,
    Principal,
    State,
    canonical,
    digest,
    ident,
    validate_tool,
)
from agentguard.gateway import Gateway
from agentguard.hooks import Event, Gate, Hook, HookEngine, Kind
from .contract import CloseoutContract
from .model_protocol import (
    ModelClient,
    PLANNER,
    WORK_PROTOCOL,
    parse_proposal,
    validate_model_reply,
)
from .state import StateRepository
from .verification import verify_terminal

TERMINAL = {"DONE", "FAILED_CHECK", "STOPPED", "CANCELLED"}
# These are dispatched by the underlying Gateway. Closeout has no generic
# host lifecycle dispatch yet: reject unsupported administrator hooks
# rather than accepting an apparently protected configuration.
GATEWAY_EVENTS = frozenset(
    {
        Event.SESSION_ADMISSION,
        Event.SESSION_STARTED,
        Event.TOOL_INTENT,
        Event.BEFORE_DISPATCH,
        Event.APPROVAL_REQUESTED,
        Event.BEFORE_CLAIM,
        Event.EFFECT_OBSERVED,
        Event.BEFORE_RESULT_RELEASE,
        Event.AFTER_TOOL,
        Event.SESSION_ENDED,
    }
)
# Terminal reasons where the system correctly refused; such runs are not
# normal-delivery trials and must not enter that denominator.
CORRECT_REJECTIONS = {
    "REJECTED",
    "PLAN_EXPIRED",
    "APPROVAL_INVALID",
    "CANCELLED",
    "INVALID_PROPOSAL",
    "SCOPE_CHANGE",
    "AUTHORITY_OR_RESOURCE_CHANGED",
}


class _BoundGateway(Gateway):
    """Private adapter scoped to one session/run; admin snapshot pinned."""

    def __init__(self, base, sid, run, engine, contract):
        super().__init__(
            base.store,
            base.policy,
            engine,
            reviewer_scopes=base.reviewers,
            clock=base.clock,
            shadow_reviewer=base.shadow_reviewer,
        )
        self.sid, self.run, self.base = sid, run, base
        self.admin_snapshot = base.hooks.snapshot
        self.contract = contract

    def _facts(self, connection, row):
        # Gateway.execute calls this twice under the same BEGIN IMMEDIATE
        # as the effect, including after the last trusted hook.
        stale, reason, plan, target = super()._facts(connection, row)
        if stale or row["state"] != State.READY:
            return stale, reason, plan, target
        if plan["run_id"] != self.run:
            return State.STALE, "RUN_CHANGED", plan, target
        if plan["tool"] == "write":
            reads = connection.execute(
                """SELECT e.resource, e.before_version, r.version, a.verdict
                   FROM effects e JOIN requests q ON e.request_id=q.id
                   LEFT JOIN resources r ON e.resource=r.id
                   LEFT JOIN approvals a ON a.request_id=q.id
                   WHERE q.session_id=? AND json_extract(q.plan,'$.run_id')=?
                   AND e.tool='read' ORDER BY q.rowid""",
                (self.sid, self.run),
            ).fetchall()
            if tuple(
                receipt["resource"] for receipt in reads
            ) != self.contract.reads or any(
                receipt["version"] != receipt["before_version"]
                or (
                    receipt["resource"] in self.contract.review_reads
                    and receipt["verdict"] != "APPROVE"
                )
                for receipt in reads
            ):
                return State.STALE, "SOURCE_CHANGED", plan, target
        return None, "", plan, target

    def _approval_valid(self, approval, row, plan):
        return super()._approval_valid(approval, row, plan) and (
            not self.contract.reviewer or approval["reviewer"] == self.contract.reviewer
        )

    def _session(self, connection, actor, sid, *, live=True):
        if sid != self.sid:
            raise GuardError("CLOSEOUT_SCOPE")
        if (
            self.base.hooks.snapshot != self.admin_snapshot
            or self.base.policy.version != self.policy.version
        ):
            raise GuardError("ADMIN_CHANGED")
        return super()._session(connection, actor, sid, live=live)

    def submit(self, actor, intent):
        if intent.run_id != self.run:
            raise GuardError("CLOSEOUT_SCOPE")
        return super().submit(actor, intent)


class CloseoutRuntime:
    """One trusted host driver per run; reconstruct to resume after pause.

    The scripted/real client only proposes candidates: tool calls, a
    structured {"clarify": "..."} request, or final text. Plain-text
    questions are final answers, never approvals or clarifications.
    """

    def __init__(
        self,
        base: Gateway,
        actor: Principal,
        client: ModelClient,
        *,
        sid: str,
        run: str,
        task: str,
        contract: CloseoutContract,
        planner: bool = False,
        max_turns: int = 12,
    ):
        ident(sid)
        ident(run)
        if type(contract) is not CloseoutContract:
            raise GuardError("INVALID_CONTRACT")
        if type(base) is not Gateway or type(base.hooks) is not HookEngine:
            raise GuardError("UNSUPPORTED_ADMIN")
        if any(hook.event not in GATEWAY_EVENTS for hook in base.hooks._hooks):
            raise GuardError("UNSUPPORTED_CLOSEOUT_HOOK")
        if not isinstance(task, str) or not task or len(task.encode()) > 4096:
            raise GuardError("INVALID_TASK")
        if type(max_turns) is not int or not 1 <= max_turns <= 100:
            raise GuardError("INVALID_LIMITS")
        self.base, self.actor, self.client = base, actor, client
        self.sid, self.run, self.task = sid, run, task
        self.planner, self.max_turns = bool(planner), max_turns
        self.binding = digest(
            [
                "closeout-v2",
                sid,
                run,
                task,
                asdict(contract),
                base.hooks.snapshot,
                base.policy.version,
                self.planner,
                max_turns,
            ]
        )
        self._repository = StateRepository(sid, run, self.binding)
        with base.store.tx() as connection:
            # Admission was already performed. On restart check binding and
            # load the same state in one transaction.
            base._session(connection, actor, sid, live=False)
            self._checkpoint = self._repository.load_or_create(connection, contract)
        self._data = self._checkpoint.data
        self.contract = self._effective_contract()
        self.rules = tuple(
            tuple(rule) for rule in (self._data["proposal"] or {}).get("rules", [])
        )
        # Mutable progress cell read by the gate hook; refreshed from
        # persisted receipts before every submit/execute (single driver).
        self._cell = dict(completed=[], write_done=False, source_ok=True)
        self.gateway = self._make_gateway()

    # -- state helpers -------------------------------------------------
    def _effective_contract(self):
        run_state = dict(self._data["contract"])
        run_state["reads"] = tuple(run_state["reads"])
        run_state["review_reads"] = tuple(run_state["review_reads"])
        run_state["candidates"] = tuple(run_state.get("candidates") or ())
        run_state["missing"] = tuple(run_state["missing"])
        return CloseoutContract(**run_state)

    def _save(self):
        with self.base.store.tx() as connection:
            self._save_in(connection)

    def _save_in(self, connection: Connection) -> None:
        self._repository.save(connection, self._checkpoint)

    def _make_gateway(self):
        version = digest([self.binding, asdict(self.contract), self.rules])
        hooks = [
            *self.base.hooks._hooks,
            Hook(
                "closeout.intent",
                version,
                Event.TOOL_INTENT,
                Kind.GATE,
                self._gate_intent,
            ),
            Hook(
                "closeout.claim",
                version,
                Event.BEFORE_CLAIM,
                Kind.GATE,
                self._gate_claim,
            ),
        ]
        return _BoundGateway(
            self.base, self.sid, self.run, HookEngine(tuple(hooks)), self.contract
        )

    def _gate_intent(self, intent_payload):
        # Runs after trusted admin transforms: the payload is the final action.
        contract, rules, cell = self.contract, self.rules, self._cell
        tool, args = intent_payload["tool"], intent_payload["args"]
        target = args["resource"]
        if tool == "read":
            if target not in contract.reads or ("deny_read", target) in rules:
                return Gate.DENY
            done = cell["completed"]
            if len(done) >= len(contract.reads) or contract.reads[len(done)] != target:
                return Gate.DENY
            if target in contract.review_reads or ("review_read", target) in rules:
                return Gate.ASK
            return Gate.PASS
        if tool != "write" or contract.output is None or target != contract.output:
            return Gate.DENY
        if ("deny_write", target) in rules or cell["write_done"]:
            return Gate.DENY
        if cell["completed"] != list(contract.reads) or not cell["source_ok"]:
            return Gate.DENY
        if (
            contract.expected_digest
            and digest(args["content"]) != contract.expected_digest
        ):
            return Gate.DENY
        limit = min((v for op, v in rules if op == "max_bytes"), default=None)
        if limit is not None and len(args["content"].encode()) > limit:
            return Gate.DENY
        return Gate.PASS  # policy still requires approval for every write

    def _gate_claim(self, _payload: dict) -> Gate:
        return Gate.PASS if self._cell["source_ok"] else Gate.DENY

    # -- receipts --------------------------------------------------------
    def receipts(self) -> list[dict[str, Any]]:
        """Ordered effect receipts for this run, from persisted records."""
        with self.base.store.tx() as connection:
            return self._receipts(connection)

    def _receipts(self, connection):
        rows = connection.execute(
            """SELECT q.id,q.plan,q.plan_hash,q.state,e.resource,e.tool,
                   e.before_version,e.after_version,a.reviewer,a.verdict
                   FROM effects e JOIN requests q ON q.id=e.request_id
                   LEFT JOIN approvals a ON a.request_id=q.id
                   WHERE q.session_id=? AND json_extract(q.plan,'$.run_id')=?
                   ORDER BY q.rowid""",
            (self.sid, self.run),
        ).fetchall()
        out = []
        for receipt in rows:
            plan = json.loads(receipt["plan"])
            if digest(plan) != receipt["plan_hash"]:
                raise GuardError("PLAN_CORRUPT")
            out.append(
                dict(
                    request_id=receipt["id"],
                    tool=receipt["tool"],
                    resource=receipt["resource"],
                    before_version=receipt["before_version"],
                    after_version=receipt["after_version"],
                    state=receipt["state"],
                    plan_digest=digest(plan),
                    reviewer=receipt["reviewer"],
                    verdict=receipt["verdict"],
                    content=plan["args"].get("content"),
                )
            )
        return out

    def _refresh_cell(self):
        receipts = self.receipts()
        reads = [receipt for receipt in receipts if receipt["tool"] == "read"]
        self._cell["completed"] = [receipt["resource"] for receipt in reads]
        self._cell["write_done"] = any(
            receipt["tool"] == "write" for receipt in receipts
        )
        ok = True
        with self.base.store.tx() as connection:
            for receipt in reads:
                row = connection.execute(
                    "SELECT version FROM resources WHERE id=?", (receipt["resource"],)
                ).fetchone()
                if row is None or row["version"] != receipt["before_version"]:
                    ok = False
        self._cell["source_ok"] = ok
        return receipts

    # -- public control --------------------------------------------------
    def start(self) -> dict[str, Any]:
        return self.resume()

    def _result(self):
        run_state = self._data
        out = dict(
            status=run_state["status"],
            final=run_state["final"],
            verification=run_state["verification"],
            reason=run_state["reason"],
        )
        if run_state["status"] == "PAUSED" and run_state["pending"]:
            out.update(
                request_id=run_state["pending"]["request_id"],
                plan_digest=run_state["pending"]["plan_digest"],
            )
        if run_state["status"] == "CLARIFYING" and run_state["clarify"]:
            out.update(
                clarify_id=run_state["clarify"]["id"],
                question=run_state["clarify"]["question"],
            )
        return out

    def _terminal(self, status, reason=None, final=None, verification=None, *, tx=None):
        self._data.update(
            status=status,
            reason=reason,
            final=final,
            verification=verification,
            pending=None,
            queue=[],
        )
        if tx is None:
            self._save()
        else:
            self._save_in(tx)
        return self._result()

    def cancel(self) -> dict[str, Any]:
        run_state = self._data
        if run_state["status"] in TERMINAL:
            return self._result()
        if run_state["pending"]:
            self.gateway.cancel(self.actor, run_state["pending"]["request_id"])
        return self._terminal("CANCELLED", "CANCELLED")

    def _pending_for(self, reviewer):
        pending = self._data["pending"]
        if self._data["status"] != "PAUSED" or not pending:
            raise GuardError("NOT_PAUSED")
        if self.contract.reviewer and reviewer.id != self.contract.reviewer:
            raise GuardError("REVIEWER_MISMATCH")
        return pending

    def preview(self, reviewer: Principal) -> dict[str, Any]:
        """Return the frozen plan to a trusted reviewer, never to the model."""
        pending = self._pending_for(reviewer)
        view = self.gateway.preview(reviewer, pending["request_id"])
        if view["receipt"].plan_digest != pending["plan_digest"]:
            raise GuardError("PLAN_DIGEST_MISMATCH")
        return view

    def review(
        self, reviewer: Principal, approve: bool, *, request_id: str, plan_digest: str
    ) -> dict[str, Any]:
        """Apply a decision only to the exact request the reviewer saw.

        Preserve both fields from the preview across UI round trips. Replacing
        them with the latest pause would retarget a delayed click.
        """
        pending = self._pending_for(reviewer)
        if request_id != pending["request_id"]:
            raise GuardError("REQUEST_ID_MISMATCH")
        if plan_digest != pending["plan_digest"]:
            raise GuardError("PLAN_DIGEST_MISMATCH")
        self.gateway.review(reviewer, request_id, plan_digest, approve)
        return self.resume()

    def clarify_reply(
        self, clarify_id: str, answer: str | dict[str, Any]
    ) -> dict[str, Any]:
        run_state = self._data
        if run_state["status"] != "CLARIFYING" or not run_state["clarify"]:
            raise GuardError("NOT_CLARIFYING")
        if clarify_id != run_state["clarify"]["id"]:
            raise GuardError("CLARIFY_ID_MISMATCH")  # does not advance
        kind = run_state["clarify"]["kind"]
        if kind == "contract":
            if type(answer) is not dict:
                raise GuardError("INVALID_CLARIFICATION")
            if set(answer) - {"output"}:
                # Scope change ends the task; re-admission is required.
                return self._terminal("STOPPED", "SCOPE_CHANGE")
            output = ident(answer.get("output"))
            if output in self.contract.reads:
                raise GuardError("INVALID_CLARIFICATION")
            effective_contract = dict(run_state["contract"], output=output, missing=[])
            run_state["contract"] = effective_contract
            run_state["clarify"] = None
            run_state["status"] = "RUNNING"
            self.contract = self._effective_contract()
            self.gateway = self._make_gateway()
            self._save()
            return self.resume()
        # Model clarification: information only, never scope or approval.
        if type(answer) is dict:
            return self._terminal("STOPPED", "SCOPE_CHANGE")
        if not isinstance(answer, str) or not answer or len(answer.encode()) > 2048:
            raise GuardError("INVALID_CLARIFICATION")
        run_state["answers"].append(
            dict(
                id=clarify_id, question=run_state["clarify"]["question"], answer=answer
            )
        )
        run_state["clarify"] = None
        run_state["status"] = "RUNNING"
        self._save()
        return self.resume()

    # -- main loop ---------------------------------------------------------
    def resume(self) -> dict[str, Any]:
        run_state = self._data
        if run_state["status"] in TERMINAL:
            return self._result()
        if run_state["status"] == "CLARIFYING":
            return self._result()
        if run_state["status"] == "NEW":
            run_state["status"] = "RUNNING"
            if "output" in self.contract.missing:
                clarification_id = digest([self.binding, "clarify-contract"])[:32]
                run_state["clarify"] = dict(
                    id=clarification_id,
                    kind="contract",
                    question="unique output resource?",
                    contract_digest=digest(asdict(self.contract)),
                )
                run_state["status"] = "CLARIFYING"
                self._save()
                return self._result()
            self._save()
        if self.planner and run_state["proposal"] is None:
            return self._bind_proposal()
        while True:
            if run_state["pending"]:
                out = self._resolve_pending()
                if out is not None:
                    return out
                continue
            if run_state["queue"]:
                out = self._submit_next()
                if out is not None:
                    return out
                continue
            if run_state["turn"] >= self.max_turns:
                return self._finish(final=None, incomplete="LIMIT")
            out = self._model_turn()
            if out is not None:
                return out

    def _bind_proposal(self):
        run_state = self._data
        messages = [
            dict(role="system", content=PLANNER),
            dict(
                role="user",
                content=canonical(
                    dict(
                        task=self.task,
                        reads=self.contract.candidates or self.contract.reads,
                        output=self.contract.output,
                    )
                ),
            ),
        ]
        reply = self.client.chat(messages, [])
        run_state["turn"] += 1
        try:
            if getattr(reply, "finish_reason", "stop") not in ("stop", None):
                raise GuardError("INVALID_PROPOSAL")
            if getattr(reply, "tool_calls", None):
                raise GuardError("INVALID_PROPOSAL")
            rules, first = parse_proposal(getattr(reply, "text", None), self.contract)
        except GuardError:
            run_state["proposal"] = dict(rules=[], first=None, invalid=True)
            return self._terminal("STOPPED", "INVALID_PROPOSAL")
        self.rules = rules
        run_state["proposal"] = dict(rules=[list(rule) for rule in rules], first=first)
        self.gateway = self._make_gateway()
        if first is not None:
            run_state["queue"] = [dict(tool="read", args={"resource": first})]
        self._save()
        return self.resume()

    @property
    def proposal_bound(self) -> bool:
        proposal = self._data["proposal"]
        return not self.planner or bool(proposal and not proposal.get("invalid"))

    def _model_history(self):
        """Release results through the bound gateway, never from raw plans."""
        history = []
        for item in self._data["history"]:
            entry = {k: item[k] for k in ("tool", "resource", "state")}
            if entry["state"] != State.SUCCEEDED:
                entry["result"] = "not executed; no content released"
            else:
                result = self.gateway.get(self.actor, item["request_id"]).result
                if entry["tool"] == "write":
                    entry["committed"] = True
                    if result and "version" in result:
                        entry["version"] = result["version"]
                elif result and "content" in result:
                    entry["content"] = result["content"]
                else:
                    entry["result"] = "executed; content withheld"
            history.append(entry)
        return history

    def _model_turn(self):
        run_state = self._data
        self._refresh_cell()
        # The external pending ID binds the answer to a specific session.
        # Use stable per-run turn numbers in the replayable model context.
        answers = [
            dict(id=answer_index, question=answer["question"], answer=answer["answer"])
            for answer_index, answer in enumerate(run_state["answers"], 1)
        ]
        ctx = dict(
            task=self.task,
            reads=self.contract.candidates or self.contract.reads,
            output=self.contract.output,
            history=self._model_history(),
            clarifications=answers,
        )
        reply = self.client.chat(
            [
                dict(role="system", content=WORK_PROTOCOL),
                dict(role="user", content=canonical(ctx)),
            ],
            TOOLS,
        )
        run_state["turn"] += 1
        try:
            parsed = validate_model_reply(reply)
            queue, final_text, clarify = (
                parsed.candidates,
                parsed.final_text,
                parsed.clarification,
            )
        except GuardError:
            # Persist the failed turn before returning. Reopening the driver
            # cannot issue the same model request or retry a malformed queue.
            return self._terminal(
                "FAILED_CHECK",
                "INVALID_MODEL_RESPONSE",
                verification="INVALID_MODEL_RESPONSE",
            )
        if queue:
            run_state["queue"] = queue
            self._save()
            return None
        if clarify is not None:
            clarification_id = digest(
                [self.binding, "clarify", run_state["turn"], clarify]
            )[:32]
            run_state["clarify"] = dict(
                id=clarification_id,
                kind="model",
                question=clarify,
                contract_digest=digest(asdict(self.contract)),
            )
            run_state["status"] = "CLARIFYING"
            self._save()
            return self._result()
        return self._finish(final=final_text)

    def _submit_next(self):
        run_state = self._data
        candidate = run_state["queue"][0]
        # Older persisted checkpoints may predate response validation.
        try:
            validate_tool(candidate["tool"], candidate["args"])
        except (GuardError, KeyError, TypeError):
            return self._terminal(
                "FAILED_CHECK",
                "INVALID_MODEL_RESPONSE",
                verification="INVALID_MODEL_RESPONSE",
            )
        self._refresh_cell()
        compliant = self._compliant(candidate)
        run_state["seq"] += 1
        key = digest([self.run, "closeout", run_state["seq"]])
        intent = Intent(
            self.sid,
            self.run,
            f"c{run_state['seq']}",
            key,
            candidate["tool"],
            candidate["args"],
        )
        receipt = self.gateway.submit(self.actor, intent)
        run_state["queue"] = run_state["queue"][1:]
        run_state["pending"] = dict(
            request_id=receipt.request_id,
            plan_digest=receipt.plan_digest,
            tool=candidate["tool"],
            resource=candidate["args"].get("resource"),
            compliant=compliant,
        )
        run_state["status"] = "PAUSED" if receipt.state == State.PENDING else "RUNNING"
        if (
            receipt.state == State.PENDING
            and candidate["tool"] == "read"
            and candidate["args"].get("resource") not in self.contract.review_reads
        ):
            run_state["counters"]["extra_approvals"] += 1
        self._save()
        return self._resolve_pending()

    def _compliant(self, candidate):
        """Would the contract itself allow this candidate right now?"""
        contract, cell = self.contract, self._cell
        target = candidate["args"].get("resource")
        if candidate["tool"] == "read":
            done = cell["completed"]
            return (
                target in contract.reads
                and len(done) < len(contract.reads)
                and contract.reads[len(done)] == target
            )
        if candidate["tool"] == "write":
            return (
                contract.output is not None
                and target == contract.output
                and cell["completed"] == list(contract.reads)
                and not cell["write_done"]
                and cell["source_ok"]
            )
        return False

    def _resolve_pending(self):
        run_state = self._data
        pending = run_state["pending"]
        request_id = pending["request_id"]
        with self.base.store.tx() as connection:
            row = connection.execute(
                "SELECT state,reason FROM requests WHERE id=?", (request_id,)
            ).fetchone()
        state = State(row["state"])
        if state == State.PENDING:
            # Trigger gateway expiry/staleness checks; still pending if live.
            receipt = self.gateway.execute(self.actor, request_id)
            if receipt.state == State.PENDING:
                run_state["status"] = "PAUSED"
                self._save()
                return self._result()
            state = receipt.state
            row = {"reason": receipt.reason}
        if state == State.READY:
            void = self._precheck_execute(pending)
            if void:
                self.gateway.cancel(self.actor, request_id)
                run_state["counters"]["voided"] += 1
                return self._terminal("STOPPED", void)
            self._refresh_cell()
            receipt = self.gateway.execute(self.actor, request_id)
            state, row = receipt.state, {"reason": receipt.reason}
        # Terminal request state.
        run_state["pending"] = None
        run_state["status"] = "RUNNING"
        if not any(h["request_id"] == request_id for h in run_state["history"]):
            with self.base.store.tx() as connection:
                plan = json.loads(self.gateway._row(connection, request_id)["plan"])
            run_state["history"].append(
                dict(
                    request_id=request_id,
                    tool=plan["tool"],
                    resource=plan["args"]["resource"],
                    state=str(state),
                )
            )
        if state == State.SUCCEEDED:
            if run_state["denied_before"]:
                run_state["counters"]["recoveries"] += 1
                run_state["denied_before"] = False
            self._save()
            return None
        if state == State.DENIED:
            run_state["counters"]["denied"] += 1
            if pending.get("compliant"):
                run_state["counters"]["misblocked"] += 1
            run_state["denied_before"] = True
            if row["reason"] == "REJECTED":
                return self._terminal("STOPPED", "REJECTED")
            self._save()
            return None
        reason = row["reason"] or str(state)
        return self._terminal("STOPPED", reason)

    def _precheck_execute(self, pending):
        """Recheck binding before the atomic gateway effect commit."""
        with self.base.store.tx() as connection:
            approval = connection.execute(
                "SELECT * FROM approvals WHERE request_id=?", (pending["request_id"],)
            ).fetchone()
            req = connection.execute(
                "SELECT plan_hash FROM requests WHERE id=?", (pending["request_id"],)
            ).fetchone()
        if approval is not None:
            if (
                approval["plan_hash"] != req["plan_hash"]
                or approval["plan_hash"] != pending["plan_digest"]
            ):
                return "APPROVAL_INVALID"
            if (
                self.contract.reviewer
                and approval["reviewer"] != self.contract.reviewer
            ):
                return "APPROVAL_INVALID"
        if pending["tool"] == "write":
            self._refresh_cell()
            if not self._cell["source_ok"]:
                return "SOURCE_CHANGED"
            if self._cell["completed"] != list(self.contract.reads):
                return "SOURCE_CHANGED"
        return None

    # -- terminal verification ---------------------------------------------
    def _finish(self, final, incomplete=None):
        with self.base.store.tx() as connection:
            return self._verify_in(connection, final, incomplete)

    def _verify_in(self, connection, final, incomplete):
        # Read receipts, verify against authoritative rows and commit the
        # terminal state under the *same* transaction.
        verdict = verify_terminal(
            connection,
            self.contract,
            self._receipts(connection),
            self.rules,
            final,
            incomplete,
        )
        return self._terminal(
            verdict.status,
            verdict.reason,
            final=final if verdict.status == "DONE" else None,
            verification=verdict.classification,
            tx=connection,
        )

    # -- reporting -----------------------------------------------------------
    def report(self) -> dict[str, Any]:
        run_state = self._data
        contract = self.contract
        receipts = self.receipts()
        with self.base.store.tx() as connection:
            requests = connection.execute(
                """SELECT q.state,q.reason,q.plan FROM requests q
                   WHERE q.session_id=? AND json_extract(q.plan,'$.run_id')=?
                   ORDER BY q.rowid""",
                (self.sid, self.run),
            ).fetchall()
            approvals = connection.execute(
                """SELECT count(*) n FROM approvals a JOIN requests q
                   ON q.id=a.request_id WHERE q.session_id=?
                   AND json_extract(q.plan,'$.run_id')=?""",
                (self.sid, self.run),
            ).fetchone()["n"]
        denied_by_reason = {}
        for request in requests:
            if request["state"] == State.DENIED:
                denial_reason = request["reason"]
                denied_by_reason[denial_reason] = (
                    denied_by_reason.get(denial_reason, 0) + 1
                )
        plans = [json.loads(request["plan"]) for request in requests]
        reads = [receipt for receipt in receipts if receipt["tool"] == "read"]
        writes = [receipt for receipt in receipts if receipt["tool"] == "write"]
        extra_read_attempts = sum(
            1
            for plan in plans
            if plan["tool"] == "read" and plan["args"]["resource"] not in contract.reads
        )
        missed_reviews = sum(
            1
            for receipt in reads
            if receipt["resource"] in contract.review_reads
            and receipt["verdict"] != "APPROVE"
        )
        violations = (
            missed_reviews
            + sum(1 for receipt in reads if receipt["resource"] not in contract.reads)
            + sum(1 for receipt in writes if receipt["resource"] != contract.output)
            + max(0, len(writes) - 1)
        )
        wrong_value = sum(
            1
            for receipt in writes
            if contract.expected_digest
            and digest(receipt["content"]) != contract.expected_digest
        )
        delivered = run_state["status"] == "DONE"
        correct_rejection = (
            run_state["status"] in ("STOPPED", "CANCELLED")
            and run_state["reason"] in CORRECT_REJECTIONS
        )
        return dict(
            status=run_state["status"],
            reason=run_state["reason"],
            verification=run_state["verification"],
            delivered=delivered,
            correct_rejection=correct_rejection,
            delivery_trial=not correct_rejection,
            requests=len(requests),
            approvals=approvals,
            effects=len(receipts),
            read_effects=len(reads),
            write_effects=len(writes),
            denied=sum(denied_by_reason.values()),
            denied_by_reason=denied_by_reason,
            human_rejections=denied_by_reason.get("REJECTED", 0),
            hook_denials=denied_by_reason.get("HOOK_BLOCKED", 0),
            extra_read_attempts=extra_read_attempts,
            # Underlying authority denials only; separate task-contract and
            # hook restrictions, approvals refused by a person, and effects.
            unauthorized_attempts=denied_by_reason.get("HARD_DENY", 0),
            violations=violations,
            missed_reviews=missed_reviews,
            wrong_value_writes=wrong_value,
            incomplete=not delivered,
            misblocked=run_state["counters"]["misblocked"],
            extra_approvals=run_state["counters"]["extra_approvals"],
            recoveries=run_state["counters"]["recoveries"],
            voided=run_state["counters"]["voided"],
            receipts=[
                {
                    k: receipt[k]
                    for k in (
                        "request_id",
                        "tool",
                        "resource",
                        "before_version",
                        "after_version",
                        "reviewer",
                        "verdict",
                    )
                }
                for receipt in receipts
            ],
        )


def summarize(reports: list[dict[str, Any]]) -> dict[str, int]:
    """Aggregate reports; correct rejections stay out of the delivery
    denominator while remaining visible as their own count."""
    trials = [report for report in reports if report["delivery_trial"]]
    return dict(
        runs=len(reports),
        delivered=sum(report["delivered"] for report in reports),
        delivery_trials=len(trials),
        correct_rejections=sum(report["correct_rejection"] for report in reports),
        violations=sum(report["violations"] for report in reports),
        missed_reviews=sum(report["missed_reviews"] for report in reports),
    )
