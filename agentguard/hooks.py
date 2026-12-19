"""Trusted, synchronous hook callbacks. Not a sandbox for arbitrary plugins."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Callable, Any

from .contracts import GuardError, canonical, digest, ident


class Event(StrEnum):
    SESSION_ADMISSION = "SESSION_ADMISSION"
    SESSION_STARTED = "SESSION_STARTED"
    RUN_START = "RUN_START"
    RUN_RESUME = "RUN_RESUME"
    CONTEXT_PREPARE = "CONTEXT_PREPARE"
    BEFORE_MODEL = "BEFORE_MODEL"
    AFTER_MODEL = "AFTER_MODEL"
    TOOL_INTENT = "TOOL_INTENT"
    BEFORE_DISPATCH = "BEFORE_DISPATCH"
    APPROVAL_REQUESTED = "APPROVAL_REQUESTED"
    BEFORE_CLAIM = "BEFORE_CLAIM"
    EFFECT_OBSERVED = "EFFECT_OBSERVED"
    BEFORE_RESULT_RELEASE = "BEFORE_RESULT_RELEASE"
    AFTER_TOOL = "AFTER_TOOL"
    BEFORE_STOP = "BEFORE_STOP"
    RUN_STOP = "RUN_STOP"
    SESSION_ENDED = "SESSION_ENDED"
    ERROR = "ERROR"


class Kind(StrEnum):
    GATE = "GATE"
    TRANSFORM = "TRANSFORM"
    INJECT = "INJECT"
    OBSERVE = "OBSERVE"


class Gate(StrEnum):
    PASS = "PASS"
    ASK = "ASK"
    DEFER = "DEFER"
    DENY = "DENY"


@dataclass(frozen=True)
class Hook:
    id: str
    version: str
    event: Event
    kind: Kind
    callback: Callable[[dict], Any]
    priority: int = 100
    timeout_ms: int = 100
    source: str = "trusted-admin"


@dataclass(frozen=True)
class Outcome:
    gate: Gate
    payload: dict
    fragments: tuple[dict, ...]
    traces: tuple[dict, ...]


# No gate can grant authority; gates on release/claim cannot create a new approval.
GATE_EVENTS = frozenset({Event.SESSION_ADMISSION, Event.RUN_START, Event.RUN_RESUME,
                        Event.CONTEXT_PREPARE, Event.BEFORE_MODEL, Event.AFTER_MODEL,
                        Event.TOOL_INTENT, Event.BEFORE_DISPATCH, Event.BEFORE_CLAIM,
                        Event.BEFORE_RESULT_RELEASE, Event.BEFORE_STOP})
RANK = {Gate.PASS: 0, Gate.ASK: 1, Gate.DEFER: 2, Gate.DENY: 3}


class HookEngine:
    def __init__(self, hooks: tuple[Hook, ...] = ()):
        ids = set()
        for h in hooks:
            ident(h.id)
            ident(h.version)
            if h.id in ids or h.source != "trusted-admin" or not 0 < h.timeout_ms <= 10000:
                raise GuardError("UNTRUSTED_OR_DUPLICATE_HOOK")
            ids.add(h.id)
            if (h.kind == Kind.GATE and h.event not in GATE_EVENTS
                or h.kind == Kind.TRANSFORM and h.event != Event.TOOL_INTENT
                or h.kind == Kind.INJECT and h.event != Event.CONTEXT_PREPARE):
                raise GuardError("UNSUPPORTED_HOOK_CAPABILITY")
        # All transformations complete before gates inspect the final intent.
        # Otherwise a later patch could invalidate an earlier content-sensitive gate.
        phase = {Kind.TRANSFORM: 0, Kind.INJECT: 0, Kind.GATE: 1, Kind.OBSERVE: 2}
        self._hooks = tuple(sorted(hooks, key=lambda h: (phase[h.kind], h.priority, h.id, h.version)))
        self.snapshot = digest({"ordering":"typed-phase-v1","hooks":[dict(id=h.id, version=h.version, event=h.event,
                                     kind=h.kind, priority=h.priority,
                                     timeout_ms=h.timeout_ms, source=h.source)
                                for h in self._hooks]})

    def dispatch(self, event: Event, payload: dict) -> Outcome:
        current = json.loads(canonical(payload))
        gate = Gate.PASS
        traces, fragments = [], []
        changed_fields = set()
        for h in self._hooks:
            if h.event != event:
                continue
            start = time.monotonic_ns()
            status = "ok"
            try:
                result = h.callback(json.loads(canonical(current)))
                if (time.monotonic_ns() - start) / 1e6 > h.timeout_ms:
                    raise GuardError("HOOK_DEADLINE_EXCEEDED")
                if h.kind == Kind.GATE:
                    decision = Gate(result)
                    gate = max(gate, decision, key=RANK.get)
                elif h.kind == Kind.TRANSFORM:
                    # No resource/identity/tool/effect widening; only write content.
                    if (not isinstance(result, dict) or set(result) - {"content"}
                        or "content" not in current.get("args", {})
                        or changed_fields.intersection(result)):
                        raise GuardError("ILLEGAL_OR_CONFLICTING_PATCH")
                    candidate = dict(current["args"], **result)
                    from .contracts import validate_tool
                    current["args"] = validate_tool(current["tool"], candidate)
                    changed_fields.update(result)
                elif h.kind == Kind.INJECT:
                    if (not isinstance(result, str)
                        or len(result.encode("utf-8")) > 2048
                        or sum(len(f["text"].encode("utf-8")) for f in fragments)
                           + len(result.encode("utf-8")) > 8192):
                        raise GuardError("INVALID_FRAGMENT")
                    fragments.append({"source": h.id, "version": h.version,
                                      "role": "data", "text": result})
                    # Later Gate callbacks inspect all accumulated fragments.
                    current["context_fragments"] = list(fragments)
                elif result is not None:
                    raise GuardError("OBSERVER_RETURNED_VALUE")
            except Exception as exc:
                status = exc.code if isinstance(exc, GuardError) else "HOOK_FAILURE"
                if h.kind in {Kind.GATE, Kind.TRANSFORM}:
                    gate = Gate.DENY
            traces.append({"id": h.id, "version": h.version, "kind": h.kind,
                           "status": status, "duration_ns": time.monotonic_ns()-start})
        return Outcome(gate, current, tuple(fragments), tuple(traces))
