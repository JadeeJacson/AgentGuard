"""Closeout round 1 host adapter namespace (ADR 0023)."""

from .runtime import CloseoutContract, CloseoutRuntime, parse_proposal, summarize

__all__ = ["CloseoutContract", "CloseoutRuntime", "parse_proposal", "summarize"]
