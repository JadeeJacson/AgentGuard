"""Public Python API for the task-bound runtime (ADRs 0023–0025)."""

from .runtime import CloseoutContract, CloseoutRuntime, parse_proposal, summarize

__all__ = ["CloseoutContract", "CloseoutRuntime", "parse_proposal", "summarize"]
