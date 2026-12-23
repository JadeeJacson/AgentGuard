"""Immutable boundary values and canonical serialization."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, asdict
from enum import StrEnum
from typing import Any


class GuardError(Exception):
    """Safe structured failure, never includes private request content."""
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class Decision(StrEnum):
    DENY = "DENY"
    ASK = "ASK"
    ALLOW = "ALLOW"


class State(StrEnum):
    DENIED = "DENIED"
    PENDING = "PENDING"
    READY = "READY"
    CLAIMED = "CLAIMED"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"
    STALE = "STALE"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


TERMINAL = frozenset({State.DENIED, State.SUCCEEDED, State.FAILED,
                      State.UNKNOWN, State.STALE, State.CANCELLED, State.EXPIRED})
IDENT = re.compile(r"[a-zA-Z0-9_.:-]{1,100}\Z")


def ident(value: Any) -> str:
    if not isinstance(value, str) or not IDENT.fullmatch(value):
        raise GuardError("INVALID_IDENTIFIER")
    return value


def canonical(value: Any) -> str:
    # v1 uses strings, integral values, bools and null; float/NaN not used in plans.
    try:
        return json.dumps(value, sort_keys=True, ensure_ascii=False,
                          separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, UnicodeError) as exc:
        raise GuardError("INVALID_JSON") from exc


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class Principal:
    id: str
    role: str  # resolved by trusted server, never accepted in an intent body


@dataclass(frozen=True, slots=True)
class Intent:
    session_id: str
    run_id: str
    tool_call_id: str
    client_request_id: str
    tool: str
    args: dict[str, Any]

    def validated(self) -> dict[str, Any]:
        for val in (self.session_id, self.run_id, self.tool_call_id,
                    self.client_request_id, self.tool):
            ident(val)
        if not isinstance(self.args, dict):
            raise GuardError("INVALID_ARGUMENTS")
        return asdict(self)


@dataclass(frozen=True, slots=True)
class Receipt:
    request_id: str
    state: State
    reason: str
    plan_digest: str
    result: dict[str, Any] | None = None


def validate_tool(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    if tool not in {"read", "write"}:
        raise GuardError("UNREGISTERED_TOOL")
    expected = {"resource"} if tool == "read" else {"resource", "content"}
    if not isinstance(args, dict) or set(args) != expected:
        raise GuardError("INVALID_ARGUMENTS")
    resource = ident(args["resource"])
    if tool == "read":
        return {"resource": resource}
    content = args["content"]
    try:
        valid = isinstance(content, str) and len(content.encode("utf-8")) <= 16384
    except UnicodeError:
        valid = False
    if not valid:
        raise GuardError("INVALID_CONTENT")
    return {"resource": resource, "content": content}
