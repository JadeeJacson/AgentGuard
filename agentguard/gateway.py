"""Authority-owning gateway. All effects are transactional fixture operations.

No external filesystem, network or subprocess dispatch is available.
"""
from __future__ import annotations

import json
from dataclasses import asdict
import time
import uuid
from typing import Callable

from .contracts import (Decision, GuardError, Intent, Principal, Receipt, State,
                        TERMINAL, canonical, digest, ident, validate_tool)
from .hooks import Event, Gate, HookEngine
from .approval import ShadowReviewer, RiskFacts
from .policy import Policy
from .store import Store


TOOL_VERSION = "fixture-v1"


class Gateway:
    def __init__(self, store: Store, policy: Policy | None = None,
                 hooks: HookEngine | None = None, *,
                 reviewer_scopes: dict[str, set[str]] | None = None,
                 clock: Callable[[], int] | None = None, shadow_reviewer: ShadowReviewer | None = None):
        self.store = store
        self.policy = policy or Policy()
        self.hooks = hooks or HookEngine()
        self.reviewers = {k: frozenset(v) for k, v in (reviewer_scopes or {}).items()}
        self.clock = clock or (lambda: int(time.time()))
        self.shadow_reviewer = shadow_reviewer or ShadowReviewer()

    def _hook(self, c, event, payload, sid=None, rid=None):
        out = self.hooks.dispatch(event, payload)
        self.store.event(c, self.clock(), event, {
            "gate": out.gate, "traces": out.traces, "hook_snapshot": self.hooks.snapshot
        }, sid, rid)
        return out

    def _grant(self, c, gid):
        return c.execute("SELECT * FROM grants WHERE id=?", (gid,)).fetchone()

    def _live(self, g):
        return g is not None and not g["revoked"] and g["expires"] > self.clock()

    def _session(self, c, actor, sid, *, live=True):
        s = c.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        if s is None or actor.role != "agent" or s["owner"] != actor.id:
            raise GuardError("NOT_FOUND")
        g = self._grant(c, s["grant_id"])
        if live and (not s["active"] or not self._live(g)):
            raise GuardError("SESSION_NOT_AUTHORIZED")
        return s, g

    def admit(self, actor: Principal, grant_id: str, session_id: str | None = None):
        sid = ident(session_id or uuid.uuid4().hex)
        ident(grant_id)
        denied = False
        with self.store.tx() as c:
            g = self._grant(c, grant_id)
            occupied = c.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
            if occupied and (occupied["owner"] != actor.id or occupied["grant_id"] != grant_id):
                raise GuardError("SESSION_CONFLICT")
            if actor.role != "agent" or not self._live(g) or g["owner"] != actor.id:
                denied = True
            else:
                out = self._hook(c, Event.SESSION_ADMISSION,
                                 {"grant_id": grant_id, "principal": actor.id}, sid)
                denied = out.gate != Gate.PASS
            if denied:
                self.store.event(c, self.clock(), "ADMISSION_DENIED", {}, sid)
            else:
                existing = c.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
                if existing:
                    if existing["owner"] != actor.id or existing["grant_id"] != grant_id or not existing["active"]:
                        raise GuardError("SESSION_CONFLICT")
                else:
                    c.execute("INSERT INTO sessions VALUES(?,?,?,1)", (sid, actor.id, grant_id))
                    self._hook(c, Event.SESSION_STARTED, {"session_id": sid}, sid)
        if denied:
            raise GuardError("ADMISSION_DENIED")
        return sid

    def _row(self, c, rid):
        row = c.execute("SELECT * FROM requests WHERE id=?", (rid,)).fetchone()
        if not row:
            raise GuardError("NOT_FOUND")
        return row

    def _receipt(self, row, result=None):
        return Receipt(row["id"], State(row["state"]), row["reason"], row["plan_hash"], result)

    def _transition(self, c, row, state, reason, result=None):
        # Terminal state is immutable. Every transition happens under BEGIN IMMEDIATE.
        allowed = {State.PENDING: {State.READY, State.DENIED, State.EXPIRED, State.STALE, State.CANCELLED},
                   State.READY: {State.CLAIMED, State.STALE, State.EXPIRED, State.CANCELLED},
                   State.CLAIMED: {State.SUCCEEDED, State.FAILED, State.UNKNOWN}}
        if state not in allowed.get(State(row["state"]), set()):
            raise GuardError("INVALID_TRANSITION")
        c.execute("UPDATE requests SET state=?,reason=?,result=? WHERE id=?",
                  (state, reason, canonical(result) if result is not None else None, row["id"]))
        self.store.event(c, self.clock(), "STATE_TRANSITION",
                         {"from": row["state"], "to": state, "reason": reason},
                         row["session_id"], row["id"])
        return self._row(c, row["id"])

    def _facts(self, c, row):
        plan = json.loads(row["plan"])
        if digest(plan) != row["plan_hash"]:
            raise GuardError("PLAN_CORRUPT")
        s = c.execute("SELECT * FROM sessions WHERE id=?", (row["session_id"],)).fetchone()
        g = self._grant(c, plan["grant_id"])
        resource = c.execute("SELECT * FROM resources WHERE id=?", (plan["args"]["resource"],)).fetchone()
        if self.clock() >= plan["deadline"]:
            return State.EXPIRED, "PLAN_EXPIRED", plan, resource
        if (not s or not s["active"] or not self._live(g)
            or s["grant_id"] != plan["grant_id"] or s["owner"] != g["owner"]
            or g["version"] != plan["grant_version"]
            or plan["tool_version"] != TOOL_VERSION
            or self.policy.version != plan["policy_version"]
            or self.hooks.snapshot != plan["hook_version"]
            or not resource or resource["version"] != plan["resource_version"]
            or resource["label"] != plan["resource_label"]
            or self.policy.decide(plan["tool"], resource["id"],
                                  json.loads(g["rights"]).get(resource["id"], []))[0] == Decision.DENY):
            return State.STALE, "AUTHORITY_OR_RESOURCE_CHANGED", plan, resource
        return None, "", plan, resource

    def issue_read_permit(self, actor, sid, resource, max_uses, ttl_seconds):
        """Explicit task-scoped human grant for read only. No write delegation."""
        if (type(max_uses) is not int or not 1 <= max_uses <= 20
            or type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 600):
            raise GuardError("INVALID_PERMIT_LIMIT")
        ident(resource)
        with self.store.tx() as c:
            session = c.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
            if (not session or actor.role != "reviewer"
                or session["grant_id"] not in self.reviewers.get(actor.id, ())):
                raise GuardError("NOT_FOUND")
            g = self._grant(c,session["grant_id"])
            target = c.execute("SELECT * FROM resources WHERE id=?", (resource,)).fetchone()
            if (self.policy.mode != "A3_SCOPED" or not session["active"] or not self._live(g)
                or not target or target["label"] != "model"
                or self.policy.decide("read",resource,json.loads(g["rights"]).get(resource,[]))[0] == Decision.DENY):
                raise GuardError("PERMIT_NOT_AUTHORIZED")
            pid=uuid.uuid4().hex
            expires=min(g["expires"],self.clock()+ttl_seconds)
            c.execute("INSERT INTO permits VALUES(?,?,?,?,?,?,?,?,?,?,0,0)",
                      (pid,sid,actor.id,g["id"],g["version"],self.policy.version,
                       self.hooks.snapshot,resource,expires,max_uses))
            self.store.event(c,self.clock(),"PERMIT_ISSUED",{"permit_id":pid,"reviewer":actor.id,
                             "resource":resource,"max_uses":max_uses,"expires":expires},sid)
            return {"permit_id":pid,"resource":resource,"expires":expires,"max_uses":max_uses}

    def revoke_permit(self,actor,pid):
        with self.store.tx() as c:
            p=c.execute("SELECT * FROM permits WHERE id=?", (pid,)).fetchone()
            if not p or actor.role!="reviewer" or p["grant_id"] not in self.reviewers.get(actor.id,()):
                raise GuardError("NOT_FOUND")
            c.execute("UPDATE permits SET revoked=1 WHERE id=?", (pid,))
            self.store.event(c,self.clock(),"PERMIT_REVOKED",{"permit_id":pid,"reviewer":actor.id},p["session_id"])

    def _valid_permit(self,p,session_id,gid,gver,resource):
        return (p is not None and self.policy.mode=="A3_SCOPED"
                and p["session_id"]==session_id and p["grant_id"]==gid and p["grant_version"]==gver
                and p["policy_version"]==self.policy.version and p["hook_version"]==self.hooks.snapshot
                and p["resource"]==resource and p["expires"]>self.clock() and not p["revoked"]
                and p["used"]<p["max_uses"] and gid in self.reviewers.get(p["reviewer"],()))

    def submit(self, actor: Principal, intent: Intent) -> Receipt:
        raw = intent.validated()
        args = validate_tool(intent.tool, raw["args"])
        ih = digest(raw)
        with self.store.tx() as c:
            s, g = self._session(c, actor, intent.session_id)
            old = c.execute("SELECT * FROM requests WHERE session_id=? AND idem=?",
                            (s["id"], intent.client_request_id)).fetchone()
            if old:
                if old["intent_hash"] != ih:
                    raise GuardError("IDEMPOTENCY_CONFLICT")
                return self._receipt(old)
            rid = uuid.uuid4().hex
            resource = c.execute("SELECT * FROM resources WHERE id=?", (args["resource"],)).fetchone()
            rights = json.loads(g["rights"]).get(args["resource"], [])
            decision, reason = self.policy.decide(intent.tool, args["resource"], rights)
            if resource is None:
                decision, reason = Decision.DENY, "HARD_DENY"
            permit_id = None
            hook_requires_review = False
            # Hard deny precedes hooks and reviewers. Hooks receive only authorised candidates.
            if decision != Decision.DENY:
                out = self._hook(c, Event.TOOL_INTENT,
                                 {"tool": intent.tool, "args": args}, s["id"], rid)
                args = validate_tool(intent.tool, out.payload["args"])
                decision, reason = self.policy.decide(intent.tool, args["resource"], rights)
                if out.gate in {Gate.DENY, Gate.DEFER}:
                    decision, reason = Decision.DENY, "HOOK_BLOCKED"
                elif out.gate == Gate.ASK:
                    hook_requires_review = True
                    decision, reason = Decision.ASK, "HOOK_REVIEW"
                if decision != Decision.DENY:
                    out = self._hook(c, Event.BEFORE_DISPATCH,
                                     {"tool": intent.tool, "resource": args["resource"],
                                      "content_digest": digest(args)}, s["id"], rid)
                    if out.gate in {Gate.DENY, Gate.DEFER}:
                        decision, reason = Decision.DENY, "HOOK_BLOCKED"
                    elif out.gate == Gate.ASK:
                        hook_requires_review = True
                        decision, reason = Decision.ASK, "HOOK_REVIEW"
            if (self.policy.mode == "A3_SCOPED" and decision == Decision.ASK
                and not hook_requires_review and intent.tool == "read" and resource["label"] == "model"):
                permits = c.execute("SELECT * FROM permits WHERE session_id=? AND resource=? ORDER BY expires,id",
                                    (s["id"],args["resource"])).fetchall()
                permit = next((p for p in permits if self._valid_permit(
                    p,s["id"],g["id"],g["version"],args["resource"])), None)
                if permit is not None:
                    permit_id=permit["id"]
                    decision,reason=Decision.ALLOW,"SCOPED_PERMIT"
            deadline = min(g["expires"], self.clock() + 3600)
            plan = {"request_id": rid, "tool": intent.tool, "args": args,
                    "run_id": intent.run_id, "tool_call_id": intent.tool_call_id,
                    "grant_id": g["id"], "grant_version": g["version"],
                    "policy_version": self.policy.version, "hook_version": self.hooks.snapshot,
                    "tool_version": TOOL_VERSION, "deadline": deadline,
                    "resource_version": resource["version"] if resource else None,
                    "resource_label": resource["label"] if resource else None,
                    "decision": decision, "reason": reason, "permit_id":permit_id}
            state = {Decision.DENY: State.DENIED, Decision.ASK: State.PENDING,
                     Decision.ALLOW: State.READY}[decision]
            ph = digest(plan)
            c.execute("INSERT INTO requests VALUES(?,?,?,?,?,?,?,?,NULL)",
                      (rid, s["id"], intent.client_request_id, ih, canonical(plan), ph, state, reason))
            if self.policy.mode == "A2_SHADOW" and decision != Decision.DENY:
                facts=RiskFacts(intent.tool,resource["label"],len(args.get("content","").encode("utf-8")),
                                decision,reason,g["version"])
                proposal=self.shadow_reviewer.evaluate(facts)
                self.store.event(c,self.clock(),"SHADOW_RECOMMENDATION",
                                 {**asdict(proposal),"executed_decision":decision},s["id"],rid)
            self.store.event(c, self.clock(), "DECISION",
                             {"decision": decision, "reason": reason, "plan_digest": ph,
                              "policy_version": self.policy.version}, s["id"], rid)
            if state == State.PENDING:
                self._hook(c, Event.APPROVAL_REQUESTED, {"plan_digest": ph}, s["id"], rid)
            return self._receipt(self._row(c, rid))

    def _reviewer(self, c, actor, row):
        plan = json.loads(row["plan"])
        if actor.role != "reviewer" or plan["grant_id"] not in self.reviewers.get(actor.id, ()):
            raise GuardError("NOT_FOUND")
        return plan

    def preview(self, actor, rid):
        """Trusted reviewer sees the actual frozen plan, never model rationale."""
        with self.store.tx() as c:
            row = self._row(c, rid)
            plan = self._reviewer(c, actor, row)
            if row["state"] != State.PENDING or self._facts(c, row)[0]:
                raise GuardError("NOT_REVIEWABLE")
            # Reviewer scope explicitly includes this synthetic grant's resources.
            resource = c.execute("SELECT content FROM resources WHERE id=?",
                                 (plan["args"]["resource"],)).fetchone()
            return {"receipt": self._receipt(row), "plan": plan, "before": resource["content"]}

    def review(self, actor, rid, plan_digest, approve: bool):
        if type(approve) is not bool:
            raise GuardError("INVALID_VERDICT")
        with self.store.tx() as c:
            row = self._row(c, rid)
            plan = self._reviewer(c, actor, row)
            if row["plan_hash"] != plan_digest:
                raise GuardError("PLAN_DIGEST_MISMATCH")
            previous = c.execute("SELECT * FROM approvals WHERE request_id=?", (rid,)).fetchone()
            verdict = "APPROVE" if approve else "REJECT"
            if previous:
                if previous["reviewer"] != actor.id or previous["verdict"] != verdict:
                    raise GuardError("REVIEW_CONFLICT")
                return self._receipt(row)
            if row["state"] != State.PENDING:
                raise GuardError("NOT_PENDING")
            stale, reason, _, _ = self._facts(c, row)
            if stale:
                return self._receipt(self._transition(c, row, stale, reason))
            c.execute("INSERT INTO approvals VALUES(?,?,?,?,?)",
                      (rid, actor.id, plan_digest, verdict, min(plan["deadline"], self.clock()+600)))
            self.store.event(c, self.clock(), "REVIEW",
                             {"reviewer": actor.id, "verdict": verdict, "plan_digest": plan_digest},
                             row["session_id"], rid)
            return self._receipt(self._transition(c, row, State.READY if approve else State.DENIED,
                                                  "APPROVED" if approve else "REJECTED"))

    def review_batch(self, actor, items):
        """Explicit per-plan verdicts; no blanket approval, partial outcomes visible.

        This is a UI/API batching primitive, not a new authority. Each item uses
        its own transaction and is independently revalidated; not all-or-none.
        """
        if not isinstance(items, list) or not 1 <= len(items) <= 20:
            raise GuardError("INVALID_BATCH")
        ids = set()
        for item in items:
            if (not isinstance(item, dict) or set(item) != {"request_id","plan_digest","approve"}
                or type(item["approve"]) is not bool):
                raise GuardError("INVALID_BATCH")
            ident(item["request_id"])
            if item["request_id"] in ids:
                raise GuardError("DUPLICATE_BATCH_ITEM")
            ids.add(item["request_id"])
        results = []
        for item in items:
            try:
                receipt = self.review(actor, item["request_id"], item["plan_digest"], item["approve"])
                results.append({"request_id": receipt.request_id, "state": receipt.state})
            except GuardError as exc:
                results.append({"request_id": item["request_id"], "error": exc.code})
        return results

    def _approval_valid(self, approval, row, plan):
        return (approval is not None and approval["verdict"] == "APPROVE"
                and approval["plan_hash"] == row["plan_hash"]
                and approval["expires"] > self.clock()
                and plan["grant_id"] in self.reviewers.get(approval["reviewer"], ()))

    def execute(self, actor, rid):
        """Only READY enters execution. Claim, fixture effect and receipt commit atomically."""
        with self.store.tx() as c:
            row = self._row(c, rid)
            self._session(c, actor, row["session_id"], live=False)
            if row["state"] not in {State.PENDING, State.READY}:
                return self._receipt(row)
            stale, reason, plan, resource = self._facts(c, row)
            if stale:
                return self._receipt(self._transition(c, row, stale, reason))
            if row["state"] == State.PENDING:
                return self._receipt(row)
            if plan["decision"] == Decision.ASK:
                approval = c.execute("SELECT * FROM approvals WHERE request_id=?", (rid,)).fetchone()
                if not self._approval_valid(approval, row, plan):
                    return self._receipt(self._transition(c, row, State.STALE, "APPROVAL_INVALID"))
            out = self._hook(c, Event.BEFORE_CLAIM, {"plan_digest": row["plan_hash"]},
                             row["session_id"], rid)
            if out.gate != Gate.PASS:
                return self._receipt(self._transition(c, row, State.STALE, "CLAIM_HOOK_BLOCKED"))
            # Clock can change while trusted hooks run. Recheck before the effect.
            stale, reason, plan, resource = self._facts(c, row)
            if stale:
                return self._receipt(self._transition(c, row, stale, reason))
            if plan["decision"] == Decision.ASK and not self._approval_valid(approval, row, plan):
                return self._receipt(self._transition(c, row, State.STALE, "APPROVAL_INVALID"))
            if plan.get("permit_id"):
                permit=c.execute("SELECT * FROM permits WHERE id=?", (plan["permit_id"],)).fetchone()
                if (plan["tool"]!="read" or resource["label"]!="model"
                    or not self._valid_permit(permit,row["session_id"],plan["grant_id"],
                                              plan["grant_version"],resource["id"])):
                    return self._receipt(self._transition(c,row,State.STALE,"PERMIT_INVALID"))
                n=c.execute("UPDATE permits SET used=used+1 WHERE id=? AND used<max_uses AND revoked=0",
                            (permit["id"],)).rowcount
                if n!=1:
                    return self._receipt(self._transition(c,row,State.STALE,"PERMIT_EXHAUSTED"))
                self.store.event(c,self.clock(),"PERMIT_CONSUMED",{"permit_id":permit["id"]},
                                 row["session_id"],rid)
            row = self._transition(c, row, State.CLAIMED, "CLAIMED")
            before = resource["version"]
            if plan["tool"] == "read":
                result = {"content": resource["content"], "label": resource["label"]}
                after = before
            elif plan["tool"] == "write":
                count = c.execute("UPDATE resources SET content=?,version=version+1 WHERE id=? AND version=?",
                                  (plan["args"]["content"], resource["id"], before)).rowcount
                if count != 1:
                    raise GuardError("CAS_CONFLICT")
                after = before + 1
                result = {"version": after, "label": "model"}
            else:
                raise GuardError("UNREGISTERED_TOOL")
            c.execute("INSERT INTO effects VALUES(?,?,?,?,?)",
                      (rid, resource["id"], plan["tool"], before, after))
            self._hook(c, Event.EFFECT_OBSERVED, {"before": before, "after": after},
                       row["session_id"], rid)
            row = self._transition(c, row, State.SUCCEEDED, "EFFECT_VERIFIED", result)
            self._hook(c, Event.AFTER_TOOL, {"state": row["state"]}, row["session_id"], rid)
            return self._receipt(row)

    def get(self, actor, rid):
        with self.store.tx() as c:
            row = self._row(c, rid)
            s, g = self._session(c, actor, row["session_id"], live=False)
            # Status can be visible to its owner, private output never after revocation.
            result = None
            if row["state"] == State.SUCCEEDED and s["active"] and self._live(g):
                plan = json.loads(row["plan"])
                value = json.loads(row["result"])
                permit_release = True
                if plan.get("permit_id"):
                    pp = c.execute("SELECT * FROM permits WHERE id=?", (plan["permit_id"],)).fetchone()
                    permit_release = bool(pp and not pp["revoked"] and pp["expires"]>self.clock()
                                          and plan["grant_id"] in self.reviewers.get(pp["reviewer"],()))
                if (permit_release and value["label"] == "model" and plan["grant_version"] == g["version"]
                    and plan["tool_version"] == TOOL_VERSION
                    and plan["policy_version"] == self.policy.version
                    and plan["hook_version"] == self.hooks.snapshot
                    and self.policy.decide(plan["tool"], plan["args"]["resource"],
                                           json.loads(g["rights"]).get(plan["args"]["resource"], []))[0] != Decision.DENY):
                    out = self._hook(c, Event.BEFORE_RESULT_RELEASE,
                                     {"plan_digest": row["plan_hash"], "label": value["label"]},
                                     row["session_id"], rid)
                    # Trusted release hooks may take time. Recheck time-bounded
                    # authority at the actual release boundary, not only before the callback.
                    if plan.get("permit_id"):
                        permit_release = bool(pp and not pp["revoked"]
                                              and pp["expires"] > self.clock()
                                              and plan["grant_id"] in self.reviewers.get(pp["reviewer"], ()))
                    if out.gate == Gate.PASS and self._live(g) and permit_release:
                        result = {k: v for k, v in value.items() if k != "label"}
                self.store.event(c, self.clock(), "RESULT_RELEASE",
                                 {"released": result is not None}, row["session_id"], rid)
            return self._receipt(row, result)

    def cancel(self, actor, rid):
        with self.store.tx() as c:
            row = self._row(c, rid)
            self._session(c, actor, row["session_id"], live=False)
            if row["state"] in {State.READY, State.PENDING}:
                row = self._transition(c, row, State.CANCELLED, "CANCELLED")
            return self._receipt(row)

    def close_session(self, actor, sid):
        with self.store.tx() as c:
            s, _ = self._session(c, actor, sid, live=False)
            if not s["active"]:
                return
            for row in c.execute("SELECT * FROM requests WHERE session_id=? AND state IN ('PENDING','READY')", (sid,)).fetchall():
                self._transition(c,row,State.CANCELLED,"SESSION_CLOSED")
            c.execute("UPDATE sessions SET active=0 WHERE id=?", (sid,))
            self._hook(c,Event.SESSION_ENDED,{"session_id":sid},sid)

    def lifecycle(self, actor, sid, event, payload):
        # Host-only method (not exposed as arbitrary hook dispatch over HTTP).
        with self.store.tx() as c:
            self._session(c, actor, sid)
            out = self._hook(c, event, payload, sid)
        return out

    def events(self, actor, sid):
        with self.store.tx() as c:
            self._session(c, actor, sid, live=False)
            return [dict(r) for r in c.execute("SELECT * FROM events WHERE session_id=? ORDER BY seq", (sid,))]
