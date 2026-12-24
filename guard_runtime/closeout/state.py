"""SQLite checkpoints for one closeout run; no model or approval policy."""

import json
from dataclasses import asdict, dataclass
from sqlite3 import Connection
from typing import Any

from agentguard.contracts import GuardError, canonical
from .contract import CloseoutContract


@dataclass
class Checkpoint:
    data: dict[str, Any]
    version: int


@dataclass(frozen=True)
class StateRepository:
    session_id: str
    run_id: str
    binding: str

    def load_or_create(
        self, connection: Connection, contract: CloseoutContract
    ) -> Checkpoint:
        # Existing schema is deliberately compatible with closeout-v2.
        connection.execute("""CREATE TABLE IF NOT EXISTS closeout_state(
            sid TEXT, run TEXT, binding TEXT NOT NULL, data TEXT NOT NULL,
            version INTEGER NOT NULL, PRIMARY KEY(sid,run))""")
        row = connection.execute(
            "SELECT * FROM closeout_state WHERE sid=? AND run=?",
            (self.session_id, self.run_id),
        ).fetchone()
        if row:
            if row["binding"] != self.binding:
                raise GuardError("CLOSEOUT_BINDING_CHANGED")
            return Checkpoint(json.loads(row["data"]), row["version"])
        run_state = dict(
            status="NEW",
            turn=0,
            seq=0,
            queue=[],
            history=[],
            pending=None,
            clarify=None,
            proposal=None,
            contract=asdict(contract),
            final=None,
            verification=None,
            reason=None,
            answers=[],
            counters=dict(
                misblocked=0, extra_approvals=0, recoveries=0, voided=0, denied=0
            ),
            denied_before=False,
        )
        connection.execute(
            "INSERT INTO closeout_state VALUES(?,?,?,?,1)",
            (self.session_id, self.run_id, self.binding, canonical(run_state)),
        )
        return Checkpoint(run_state, 1)

    def save(self, connection: Connection, checkpoint: Checkpoint) -> None:
        updated_rows = connection.execute(
            "UPDATE closeout_state SET data=?,version=version+1 "
            "WHERE sid=? AND run=? AND version=?",
            (
                canonical(checkpoint.data),
                self.session_id,
                self.run_id,
                checkpoint.version,
            ),
        ).rowcount
        if updated_rows != 1:
            raise GuardError("CLOSEOUT_STATE_CONFLICT")
        checkpoint.version += 1
