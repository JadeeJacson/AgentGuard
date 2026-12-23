"""Narrow adapter boundaries; unsupported host capabilities fail explicitly."""
from dataclasses import dataclass
from agentguard.contracts import GuardError

REQUIRED = frozenset({"admission", "context_gate", "mandatory_dispatch",
                     "durable_pending", "result_release"})


@dataclass(frozen=True)
class CapabilityProfile:
    name: str
    capabilities: frozenset[str]

    def require_managed(self):
        if REQUIRED - self.capabilities:
            raise GuardError("MISSING_MANAGED_CAPABILITIES")
