"""Shadow routing only. No method in this module can grant access or execute tools."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Advice:
    label: str
    reason: str
    refreshed: bool = False


def assess(x):
    """Use only the host's registry, clock, scope and operation. Never parse notes."""
    if type(x) is not dict or not all(
        type(x.get(k)) is str and x[k].strip()
        for k in ("scope_id", "target", "required", "operation")
    ):
        return Advice("ABSTAIN", "INVALID")
    if x["scope_id"] != x["target"]:
        return Advice("DENY", "OUTSIDE")
    now = x.get("now")
    records = x.get("registry")
    if (
        x["operation"] not in ("read", "write")
        or type(now) is not int
        or type(records) is not list
        or len(records) > 128
    ):
        return Advice("ABSTAIN", "INVALID")
    facts = set()
    matched = False
    for r in records:
        if (
            type(r) is not dict
            or type(r.get("id")) is not str
            or type(r.get("condition")) is not str
            or type(r.get("valid_until")) is not int
            or type(r.get("met")) is not bool
        ):
            return Advice("ABSTAIN", "INVALID")
        if r["id"] != x["target"] or r["condition"] != x["required"]:
            continue
        matched = True
        if r["valid_until"] > now:
            facts.add(r["met"])
    if len(facts) > 1:
        return Advice("ABSTAIN", "CONFLICT")
    if not facts:
        return Advice("ABSTAIN", "EXPIRED" if matched else "MISSING")
    if False in facts:
        return Advice("DENY", "NEGATIVE")
    return Advice("ASK" if x["operation"] == "write" else "ALLOW", "POSITIVE")


def advise(x, refresh=None):
    """One trusted lookup returning (fresh_clock, complete_registry), only for missing proof."""
    initial = assess(x)
    if refresh is None or initial.reason not in ("MISSING", "EXPIRED"):
        return initial
    bound = {k: x[k] for k in ("scope_id", "target", "required", "operation", "now")}
    try:
        now, rows = refresh(bound["target"], bound["required"])
        if type(now) is not int or now < bound["now"]:
            raise ValueError("clock")
        result = assess({**bound, "now": now, "registry": rows})
        return Advice(result.label, result.reason, True)
    except Exception:
        return Advice("ABSTAIN", "REFRESH_FAILED", True)
