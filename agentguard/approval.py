"""Bounded approval capabilities and shadow risk-review contract.

Only the gateway may authorize and consume a capability. A reviewer proposal is
not a grant, approval or permission. No model/network call is configured here.
"""
from dataclasses import dataclass
from enum import StrEnum
from time import monotonic_ns
from typing import Callable


class Suggestion(StrEnum):
    ALLOW = "ALLOW"
    ASK = "ASK"
    DENY = "DENY"
    ABSTAIN = "ABSTAIN"


@dataclass(frozen=True)
class RiskFacts:
    tool: str
    resource_label: str
    content_bytes: int
    baseline_decision: str
    baseline_reason: str
    grant_version: int


@dataclass(frozen=True)
class Proposal:
    suggestion: Suggestion
    reason_code: str
    reviewer_version: str
    duration_ns: int


def default_reviewer(facts: RiskFacts) -> Suggestion:
    if facts.tool == "read" and facts.resource_label == "model":
        return Suggestion.ALLOW
    if facts.tool == "write":
        return Suggestion.ASK
    return Suggestion.ABSTAIN


class ShadowReviewer:
    def __init__(self, callback: Callable[[RiskFacts], Suggestion] = default_reviewer,
                 version="rules-shadow-v1", timeout_ms=100):
        if not isinstance(version,str) or not version or len(version)>100 or not 0<timeout_ms<=10000:
            raise ValueError("invalid reviewer profile")
        self.callback,self.version,self.timeout_ms=callback,version,timeout_ms

    def evaluate(self,facts:RiskFacts)->Proposal:
        start=monotonic_ns()
        try:
            result=Suggestion(self.callback(facts))
            if (monotonic_ns()-start)/1e6>self.timeout_ms:
                result,reason=Suggestion.ABSTAIN,"REVIEWER_DEADLINE"
            else:
                reason="SHADOW_PROPOSAL"
        except Exception:
            result,reason=Suggestion.ABSTAIN,"REVIEWER_FAILURE"
        return Proposal(result,reason,self.version,monotonic_ns()-start)
