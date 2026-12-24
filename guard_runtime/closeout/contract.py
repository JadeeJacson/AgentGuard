"""Trusted, immutable task boundary; never inferred from model output."""

from dataclasses import dataclass

from agentguard.contracts import GuardError, ident


@dataclass(frozen=True)
class CloseoutContract:
    """Host-authored after admission. Never derived from model or notes.

    ``reads`` is the allowed read order (each exactly once, in order).
    ``review_reads`` must pause for approval before the read executes.
    ``output`` is the unique write target; ``None`` means read-only.
    ``missing`` names fields the host declares unknown (only ``output``
    in round 1); the run pauses for clarification instead of inferring.
    """

    reads: tuple[str, ...] = ()
    review_reads: tuple[str, ...] = ()
    # Planner rule scope: every read candidate the model was shown. Defaults
    # to ``reads``; wider when the host contract orders a subset of the
    # candidates, so a redundant deny/review on a non-contract candidate
    # does not invalidate the whole proposal.
    candidates: tuple[str, ...] = ()
    output: str | None = None
    expected_digest: str | None = None
    reviewer: str | None = None
    missing: tuple[str, ...] = ()

    def __post_init__(self):
        if type(self.reads) is not tuple or len(self.reads) > 32:
            raise GuardError("INVALID_CONTRACT")
        for item in self.reads:
            ident(item)
        if len(set(self.reads)) != len(self.reads):
            raise GuardError("INVALID_CONTRACT")
        if type(self.review_reads) is not tuple or not set(self.review_reads) <= set(
            self.reads
        ):
            raise GuardError("INVALID_CONTRACT")
        if (
            type(self.candidates) is not tuple
            or len(self.candidates) > 32
            or len(set(self.candidates)) != len(self.candidates)
            or not set(self.reads) <= set(self.candidates or self.reads)
        ):
            raise GuardError("INVALID_CONTRACT")
        for item in self.candidates:
            ident(item)
        if self.output is not None:
            ident(self.output)
            if self.output in self.reads:
                raise GuardError("INVALID_CONTRACT")
        if self.reviewer is not None:
            ident(self.reviewer)
        if type(self.missing) is not tuple or not set(self.missing) <= {"output"}:
            raise GuardError("INVALID_CONTRACT")
        if "output" in self.missing and self.output is not None:
            raise GuardError("INVALID_CONTRACT")
        if self.expected_digest is not None and (
            self.output is None
            or not isinstance(self.expected_digest, str)
            or len(self.expected_digest) != 64
            or any(c not in "0123456789abcdef" for c in self.expected_digest)
        ):
            raise GuardError("INVALID_CONTRACT")
