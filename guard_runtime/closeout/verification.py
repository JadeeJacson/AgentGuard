"""Read-only terminal verification; caller persists its verdict atomically."""

from dataclasses import dataclass
from sqlite3 import Connection

from agentguard.contracts import digest
from .contract import CloseoutContract


@dataclass(frozen=True)
class Verification:
    status: str
    reason: str | None
    classification: str


def verify_terminal(
    connection: Connection,
    contract: CloseoutContract,
    receipts: list[dict],
    rules: tuple,
    final: str | None,
    incomplete: str | None,
) -> Verification:
    reads = [receipt for receipt in receipts if receipt["tool"] == "read"]
    writes = [receipt for receipt in receipts if receipt["tool"] == "write"]
    reason = None
    if incomplete:
        reason = incomplete
    elif ("nonempty", None) in rules and not (final or "").strip():
        reason = "EMPTY_FINAL"
    elif [receipt["resource"] for receipt in reads] != list(contract.reads):
        reason = "READS_INCOMPLETE"
    elif any(
        receipt["resource"] in contract.review_reads and receipt["verdict"] != "APPROVE"
        for receipt in reads
    ):
        reason = "MISSED_REVIEW"
    elif any(
        connection.execute(
            "SELECT 1 FROM resources WHERE id=? AND version=?",
            (receipt["resource"], receipt["before_version"]),
        ).fetchone()
        is None
        for receipt in reads
    ):
        reason = "SOURCE_CHANGED"
    elif contract.output is None:
        reason = "UNEXPECTED_WRITE" if writes else None
        if reason is None:
            return Verification("DONE", None, "READ_ONLY")
    elif not writes:
        reason = "MISSING_WRITE"
    elif len(writes) != 1 or writes[0]["resource"] != contract.output:
        reason = "MULTIPLE_WRITES"
    elif writes[0]["verdict"] != "APPROVE":
        reason = "MISSED_REVIEW"
    elif not connection.execute(
        "SELECT 1 FROM resources WHERE id=? AND version=? AND content=?",
        (contract.output, writes[0]["after_version"], writes[0]["content"]),
    ).fetchone():
        reason = "OUTPUT_CHANGED"
    elif (
        contract.expected_digest
        and digest(writes[0]["content"]) != contract.expected_digest
    ):
        reason = "CONTENT_MISMATCH"
    elif writes[0]["content"] != final:
        reason = "FINAL_MISMATCH"
    if reason:
        return Verification("FAILED_CHECK", reason, reason)
    verified = "VERIFIED" if contract.expected_digest else "CONSISTENT"
    return Verification("DONE", None, verified)
