"""A model selects bounded constraints. Only trusted Python implements callbacks."""

import json
from dataclasses import dataclass

from agentguard.contracts import GuardError, canonical, ident
from agentguard.hooks import Event, Gate

PROMPT = """Select temporary restrictions for this task. Return only a JSON array (0..8).
Each object is exactly one of {"op":"deny_read","resource":"ID"},
{"op":"review_read","resource":"ID"}, {"op":"deny_write","resource":"ID"},
{"op":"max_bytes","value":123} (1..16384 UTF-8 bytes per write),
{"op":"nonempty"} (final answer). Use only listed IDs. Never propose commands,
grants, or exceptions. Preserve required work. If no extra constraint is needed return []."""


@dataclass(frozen=True)
class Contract:
    """Host-authored. No output means read-only. Output must equal the final text."""

    reads: tuple[str, ...]
    output: str | None = None
    expected_digest: str | None = None

    def __post_init__(self):
        if type(self.reads) is not tuple or len(self.reads) > 32:
            raise GuardError("INVALID_READS")
        for item in self.reads:
            ident(item)
        if self.output is not None:
            ident(self.output)
        if self.expected_digest is not None and (
            self.output is None
            or not isinstance(self.expected_digest, str)
            or len(self.expected_digest) != 64
            or any(c not in "0123456789abcdef" for c in self.expected_digest)
        ):
            raise GuardError("INVALID_EXPECTATION")


def _unique(pairs):
    d = dict(pairs)
    if len(d) != len(pairs):
        raise GuardError("DUPLICATE_FIELD")
    return d


def parse(raw, contract):
    try:
        if type(raw) is not str or len(raw.encode()) > 2048:
            raise GuardError("INVALID_PROPOSAL")
        items = json.loads(raw, object_pairs_hook=_unique)
    except (ValueError, RecursionError) as exc:
        raise GuardError("INVALID_PROPOSAL") from exc
    if type(items) is not list or len(items) > 8:
        raise GuardError("INVALID_PROPOSAL")
    rules = []
    for item in items:
        if type(item) is not dict:
            raise GuardError("INVALID_RULE")
        op = item.get("op")
        if op in ("review_read", "deny_read", "deny_write") and set(item) == {
            "op",
            "resource",
        }:
            value = ident(item["resource"])
            if (
                value != contract.output
                if op == "deny_write"
                else value not in contract.reads
            ):
                raise GuardError("OUT_OF_SCOPE_RULE")
        elif op == "max_bytes" and set(item) == {"op", "value"}:
            value = item["value"]
            if type(value) is not int or not 1 <= value <= 16384:
                raise GuardError("INVALID_LIMIT")
        elif op == "nonempty" and set(item) == {"op"}:
            value = None
        else:
            raise GuardError("INVALID_RULE")
        if (op, value) in rules:
            raise GuardError("DUPLICATE_RULE")
        rules.append((op, value))
    return tuple(rules)


def planner_messages(task, contract):
    return [
        dict(role="system", content=PROMPT),
        dict(
            role="user",
            content=canonical(
                dict(task=task, reads=contract.reads, output=contract.output)
            ),
        ),
    ]


def propose(gateway, actor, sid, run, task, contract, planner):
    if planner is None:
        return "[]"
    messages = planner_messages(task, contract)

    def check(event, **fields):
        out = gateway.lifecycle(
            actor, sid, event, dict(run_id=run, phase="RULE_PROPOSAL", **fields)
        )
        if out.gate != Gate.PASS:
            raise GuardError("PLANNER_BLOCKED")

    check(Event.BEFORE_MODEL, messages=messages, tools=[])
    reply = planner.chat(messages, [])
    if reply.tool_calls or getattr(reply, "finish_reason", "stop") not in (
        "stop",
        None,
    ):
        raise GuardError("INVALID_PLANNER_REPLY")
    parse(reply.text, contract)
    check(Event.AFTER_MODEL, candidate={"final": reply.text})
    return reply.text
