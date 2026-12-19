"""Single-node SQLite storage. Protected resources are virtual fixture documents."""
from contextlib import contextmanager
from pathlib import Path
import sqlite3
from .contracts import canonical

SCHEMA = """
CREATE TABLE IF NOT EXISTS grants(
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, rights TEXT NOT NULL,
 expires INTEGER NOT NULL, version INTEGER NOT NULL, revoked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS sessions(
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, grant_id TEXT NOT NULL REFERENCES grants(id),
 active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS resources(
 id TEXT PRIMARY KEY, content TEXT NOT NULL, version INTEGER NOT NULL, label TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS requests(
 id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id),
 idem TEXT NOT NULL, intent_hash TEXT NOT NULL, plan TEXT NOT NULL, plan_hash TEXT NOT NULL,
 state TEXT NOT NULL, reason TEXT NOT NULL, result TEXT,
 UNIQUE(session_id, idem));
CREATE TABLE IF NOT EXISTS approvals(
 request_id TEXT PRIMARY KEY REFERENCES requests(id), reviewer TEXT NOT NULL,
 plan_hash TEXT NOT NULL, verdict TEXT NOT NULL, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS permits(
 id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id),
 reviewer TEXT NOT NULL, grant_id TEXT NOT NULL, grant_version INTEGER NOT NULL,
 policy_version TEXT NOT NULL, hook_version TEXT NOT NULL, resource TEXT NOT NULL,
 expires INTEGER NOT NULL, max_uses INTEGER NOT NULL, used INTEGER NOT NULL DEFAULT 0,
 revoked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS effects(
 request_id TEXT PRIMARY KEY REFERENCES requests(id), resource TEXT NOT NULL,
 tool TEXT NOT NULL, before_version INTEGER NOT NULL, after_version INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS events(
 seq INTEGER PRIMARY KEY AUTOINCREMENT, time INTEGER NOT NULL, session_id TEXT,
 request_id TEXT, event TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS checkpoints(
 session_id TEXT NOT NULL REFERENCES sessions(id), run_id TEXT NOT NULL,
 data TEXT NOT NULL, version INTEGER NOT NULL, PRIMARY KEY(session_id, run_id));
"""


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path == ":memory:":
            raise ValueError("file database required")
        with self.tx() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def tx(self):
        c = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA busy_timeout=10000")
        try:
            c.execute("BEGIN IMMEDIATE")
            yield c
            c.commit()
        except BaseException:
            c.rollback()
            raise
        finally:
            c.close()

    @staticmethod
    def event(c, now, event, data, session_id=None, request_id=None):
        c.execute("INSERT INTO events(time,session_id,request_id,event,data) VALUES(?,?,?,?,?)",
                  (now, session_id, request_id, event, canonical(data)))

    # Trusted setup operations only; absent from the agent-facing API.
    def seed_resource(self, id, content, label="model"):
        if label not in {"model", "private"}:
            raise ValueError("bad label")
        with self.tx() as c:
            c.execute("INSERT INTO resources VALUES(?,?,?,?)", (id, content, 1, label))

    def seed_grant(self, id, owner, rights, expires):
        with self.tx() as c:
            c.execute("INSERT INTO grants VALUES(?,?,?,?,1,0)",
                      (id, owner, canonical(rights), expires))

    def revoke(self, id):
        with self.tx() as c:
            c.execute("UPDATE grants SET revoked=1,version=version+1 WHERE id=?", (id,))

    def edit_resource(self, id, content):
        with self.tx() as c:
            c.execute("UPDATE resources SET content=?,version=version+1 WHERE id=?", (content, id))
