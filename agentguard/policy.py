"""Deterministic decision point; the Gateway is the enforcement point."""
from dataclasses import dataclass
from .contracts import Decision, digest


@dataclass(frozen=True)
class Policy:
    mode: str = "A1"
    denied_resources: tuple[str, ...] = ()
    max_auto_write_bytes: int = 0

    def __post_init__(self):
        if self.mode not in {"A0", "A1", "A2_SHADOW", "A3_SCOPED"}:
            raise ValueError("unsupported policy")
        # Write auto approval is intentionally unavailable in this foundation.
        if self.max_auto_write_bytes != 0:
            raise ValueError("auto write not implemented")

    @property
    def version(self):
        return digest({"mode": self.mode, "denied": sorted(self.denied_resources),
                       "max_auto_write_bytes": self.max_auto_write_bytes,
                       "rules": "v1"})

    def decide(self, tool, resource, rights):
        if resource in self.denied_resources or tool not in rights:
            return Decision.DENY, "HARD_DENY"
        if self.mode in {"A0", "A3_SCOPED"} or tool == "write":
            return Decision.ASK, "REVIEW_REQUIRED"
        return Decision.ALLOW, "SCOPED_READ"
