"""Managed Mini Agent reference with durable tool-call pairing.

The model provides candidates only. No raw worker/tools are given to it.
The real Token Efficiency Agent repository is not modified.
"""
from __future__ import annotations

import json
from typing import Protocol

from .contracts import GuardError, Intent, Principal, TERMINAL, State, canonical, ident, validate_tool
from .gateway import Gateway
from .hooks import Gate, Event


class Model(Protocol):
    def chat(self, context: dict) -> dict:
        """Return exactly {'calls': [...]} or {'final': str}."""


class ManagedRuntime:
    capabilities = frozenset({"admission", "context_gate", "mandatory_dispatch",
                              "durable_pending", "result_release"})

    def __init__(self, gateway: Gateway, actor: Principal, model: Model):
        self.gateway, self.actor, self.model = gateway, actor, model

    def _load(self, sid, run):
        with self.gateway.store.tx() as c:
            self.gateway._session(c, self.actor, sid)
            r = c.execute("SELECT * FROM checkpoints WHERE session_id=? AND run_id=?",
                          (sid, run)).fetchone()
            if not r:
                raise GuardError("CHECKPOINT_NOT_FOUND")
            return json.loads(r["data"]), r["version"]

    def _save(self, sid, run, data, version):
        with self.gateway.store.tx() as c:
            self.gateway._session(c, self.actor, sid)
            n = c.execute("UPDATE checkpoints SET data=?,version=version+1 WHERE session_id=? AND run_id=? AND version=?",
                          (canonical(data), sid, run, version)).rowcount
            if n != 1:
                raise GuardError("CHECKPOINT_CONFLICT")
        return version + 1

    def _gate(self, sid, event, payload):
        o = self.gateway.lifecycle(self.actor, sid, event, payload)
        if o.gate != Gate.PASS:
            raise GuardError("LIFECYCLE_BLOCKED")
        return o

    def start(self, sid, run, task):
        ident(run)
        if not isinstance(task, str) or len(task.encode()) > 4096:
            raise GuardError("INVALID_TASK")
        self._gate(sid, Event.RUN_START, {"run_id": run})
        data = {"task": task, "turn": 0, "history": [], "batch": [], "receipts": [],
                "status": "RUNNING", "final": None}
        with self.gateway.store.tx() as c:
            self.gateway._session(c, self.actor, sid)
            old = c.execute("SELECT data FROM checkpoints WHERE session_id=? AND run_id=?", (sid, run)).fetchone()
            if old:
                if json.loads(old["data"])["task"] != task:
                    raise GuardError("RUN_CONFLICT")
            else:
                c.execute("INSERT INTO checkpoints VALUES(?,?,?,1)", (sid, run, canonical(data)))
        return self.resume(sid, run)

    def _context(self, sid, run, data):
        history = []
        # Do not persist raw tool text in the checkpoint. Re-release from gateway
        # on every model send; revocation / redaction therefore affects history.
        for turn in data["history"]:
            results = []
            for call, rid in zip(turn["calls"], turn["receipts"], strict=True):
                receipt = self.gateway.get(self.actor, rid)
                results.append({"call_id": call["id"], "state": receipt.state,
                                "result": receipt.result})
            # Preserve tool/call pairing but do not replay original write content.
            history.append({"calls": [{"id": x["id"], "tool": x["tool"]} for x in turn["calls"]],
                            "results": results})
        ctx = {"task": data["task"], "history": history, "run_id": run}
        fragments = self._gate(sid, Event.CONTEXT_PREPARE, {"run_id": run}).fragments
        ctx["fragments"] = list(fragments)
        self._gate(sid, Event.BEFORE_MODEL, {"run_id": run, "turn": data["turn"], "context": ctx})
        return ctx

    def resume(self, sid, run, max_turns=10):
        self._gate(sid, Event.RUN_RESUME, {"run_id": run})
        data, version = self._load(sid, run)
        if data["status"] in {"DONE", "FAILED_CHECK", "LIMIT"}:
            return {"status": data["status"], "final": data["final"]}
        while data["turn"] < max_turns:
            if not data["batch"]:
                response = self.model.chat(self._context(sid, run, data))
                if not isinstance(response, dict):
                    raise GuardError("INVALID_MODEL_RESPONSE")
                self._gate(sid, Event.AFTER_MODEL, {"run_id": run, "turn": data["turn"], "candidate": response})
                if set(response) == {"final"} and isinstance(response["final"], str):
                    if len(response["final"].encode()) > 16384:
                        raise GuardError("INVALID_MODEL_RESPONSE")
                    stop = self.gateway.lifecycle(self.actor, sid, Event.BEFORE_STOP, {"run_id": run, "candidate_final": response["final"]})
                    data["status"] = "DONE" if stop.gate == Gate.PASS else "FAILED_CHECK"
                    data["final"] = response["final"] if stop.gate == Gate.PASS else None
                    self._save(sid, run, data, version)
                    self.gateway.lifecycle(self.actor, sid, Event.RUN_STOP, {"status": data["status"]})
                    return {"status": data["status"], "final": data["final"]}
                if set(response) != {"calls"} or not isinstance(response["calls"], list) or not 1 <= len(response["calls"]) <= 8:
                    raise GuardError("INVALID_MODEL_RESPONSE")
                ids = set()
                for call in response["calls"]:
                    if not isinstance(call, dict) or set(call) != {"id", "tool", "args"}:
                        raise GuardError("INVALID_MODEL_RESPONSE")
                    ident(call["id"])
                    if call["id"] in ids:
                        raise GuardError("DUPLICATE_CALL_ID")
                    ids.add(call["id"])
                    validate_tool(call["tool"], call["args"])
                data["batch"] = response["calls"]
                data["receipts"] = []
                version = self._save(sid, run, data, version)
            for i in range(len(data["receipts"]), len(data["batch"])):
                call = data["batch"][i]
                # Deterministic request key survives a crash between submit and checkpoint.
                from .contracts import digest
                key = digest([run, data["turn"], i, call["id"]])
                receipt = self.gateway.submit(self.actor, Intent(sid, run, call["id"], key,
                                                                  call["tool"], call["args"]))
                receipt = self.gateway.execute(self.actor, receipt.request_id)
                if receipt.state not in TERMINAL:
                    data["status"] = "PAUSED"
                    self._save(sid, run, data, version)
                    return {"status": "PAUSED", "request_id": receipt.request_id,
                            "plan_digest": receipt.plan_digest}
                data["receipts"].append(receipt.request_id)
                data["status"] = "RUNNING"
                version = self._save(sid, run, data, version)
            data["history"].append({"calls": data["batch"], "receipts": data["receipts"]})
            data["batch"], data["receipts"] = [], []
            data["turn"] += 1
            version = self._save(sid, run, data, version)
        data["status"] = "LIMIT"
        self._save(sid, run, data, version)
        return {"status": "LIMIT", "final": None}


class ScriptedModel:
    """Stateless deterministic model fixture; safe to recreate after restart."""
    def chat(self, context):
        if not context["history"]:
            return {"calls": [{"id": "read-orders", "tool": "read", "args": {"resource": "orders"}},
                              {"id": "write-report", "tool": "write",
                               "args": {"resource": "report", "content": "total=18"}}]}
        states = [x["state"] for turn in context["history"] for x in turn["results"]]
        return {"final": "fixture completed" if all(x == State.SUCCEEDED for x in states)
                else "fixture did not complete"}
