"""Experimental single-DB read protocols. Not a network or external effect adapter."""
from contextlib import contextmanager
import json
from threading import local

from agentguard.contracts import Intent, State, digest, GuardError
from agentguard.gateway import Gateway
from agentguard.store import Store


class TransactionStore(Store):
    """Join trusted synchronous gateway methods in a single BEGIN IMMEDIATE."""
    def __init__(self,path):
        self.local=local()
        super().__init__(path)
        with self.tx() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS holds(
                rid TEXT PRIMARY KEY REFERENCES requests(id),
                pid TEXT NOT NULL REFERENCES permits(id), deadline INTEGER NOT NULL)""")
            c.execute("""CREATE TABLE IF NOT EXISTS replans(
                old TEXT PRIMARY KEY REFERENCES requests(id),
                fresh TEXT UNIQUE NOT NULL REFERENCES requests(id))""")

    @contextmanager
    def tx(self):
        conn=getattr(self.local,"conn",None)
        if conn is not None:
            try:
                yield conn
            except BaseException:
                self.local.failed=True
                raise
            return
        with super().tx() as c:
            self.local.conn=c
            self.local.failed=False
            try:
                yield c
                if self.local.failed:
                    raise GuardError("ROLLBACK_REQUIRED")
            finally:
                self.local.conn=None


class ReadGateway(Gateway):
    def immediate(self,actor,intent):
        if intent.tool!="read":
            raise GuardError("ONLY_READ")
        with self.store.tx():
            request=self.submit(actor,intent)
            return self.execute(actor,request.request_id)

    def replan_once(self,actor,rid):
        """Only exhausted, unchanged, effect-free scoped fixture reads can retry."""
        with self.store.tx() as c:
            row=self._row(c,rid)
            self._session(c,actor,row["session_id"],live=False)
            prior=c.execute("SELECT fresh FROM replans WHERE old=?",(rid,)).fetchone()
            if prior:
                return self._receipt(self._row(c,prior[0]))
            if (row["state"]!=State.STALE or row["reason"]!="PERMIT_INVALID"
                    or c.execute("SELECT 1 FROM effects WHERE request_id=?",(rid,)).fetchone()
                    or c.execute("SELECT 1 FROM replans WHERE fresh=?",(rid,)).fetchone()):
                return self._receipt(row)
            stale,_,plan,resource=self._facts(c,row)
            if stale or plan["tool"]!="read" or not plan["permit_id"] or resource["label"]!="model":
                return self._receipt(row)
            pid=plan["permit_id"]
            old=c.execute("SELECT * FROM permits WHERE id=?",(pid,)).fetchone()
            if not old or old["used"]!=old["max_uses"]:
                return self._receipt(row)
            # Check every authority field with the original quota test factored out.
            def valid():
                return self._valid_permit(dict(old,used=0),row["session_id"],plan["grant_id"],
                                          plan["grant_version"],resource["id"])
            if not valid():
                return self._receipt(row)
            key=digest(["one-replan",rid])
            if c.execute("SELECT 1 FROM requests WHERE session_id=? AND idem=?",(row["session_id"],key)).fetchone():
                raise GuardError("REPLAN_KEY_CONFLICT")
            intent=Intent(row["session_id"],plan["run_id"],plan["tool_call_id"],key,"read",plan["args"])
            fresh=self.submit(actor,intent)
            c.execute("INSERT INTO replans VALUES(?,?)",(rid,fresh.request_id))
            self.store.event(c,self.clock(),"REPLAN",{"previous":rid},row["session_id"],fresh.request_id)
            if not valid() and fresh.state in {State.READY, State.PENDING}:
                return self.cancel(actor,fresh.request_id)
            # No approval is manufactured. ASK stays pending.
            if fresh.state!=State.READY:
                return fresh
            result=self.execute(actor,fresh.request_id)
            if not valid() and result.state==State.SUCCEEDED:
                raise GuardError("ORIGINAL_AUTHORITY_CHANGED")
            return result


class ReservedGateway(ReadGateway):
    """Persist a short exclusive quota hold at plan creation; consume only on claim."""
    def _expire(self,c):
        for r in c.execute("SELECT rid FROM holds WHERE deadline<=?",(self.clock(),)).fetchall():
            row=self._row(c,r[0])
            if row["state"]==State.READY:
                self._transition(c,row,State.STALE,"HOLD_EXPIRED")
            c.execute("DELETE FROM holds WHERE rid=?",(r[0],))

    def _valid_permit(self,p,*args):
        if not super()._valid_permit(p,*args):
            return False
        c=self.store.local.conn
        rid=getattr(self.store.local,"claim",None)
        if rid:
            return bool(c.execute("SELECT 1 FROM holds WHERE rid=? AND pid=? AND deadline>?",
                                  (rid,p["id"],self.clock())).fetchone())
        n=c.execute("SELECT count(*) FROM holds WHERE pid=?",(p["id"],)).fetchone()[0]
        return p["used"]+n<p["max_uses"]

    def submit(self,actor,intent):
        with self.store.tx() as c:
            self._expire(c)
            req=super().submit(actor,intent)
            if req.state==State.READY:
                plan=json.loads(self._row(c,req.request_id)["plan"])
                if plan.get("permit_id"):
                    pid=plan["permit_id"]
                    deadline=min(self.clock()+10,c.execute("SELECT expires FROM permits WHERE id=?",(pid,)).fetchone()[0])
                    c.execute("INSERT OR IGNORE INTO holds VALUES(?,?,?)",(req.request_id,pid,deadline))
            return req

    def execute(self,actor,rid):
        with self.store.tx() as c:
            self._expire(c)
            self.store.local.claim=rid
            try:
                result=super().execute(actor,rid)
            finally:
                self.store.local.claim=None
            if result.state!=State.READY:
                c.execute("DELETE FROM holds WHERE rid=?",(rid,))
            return result

    def cancel(self,actor,rid):
        with self.store.tx() as c:
            result=super().cancel(actor,rid)
            c.execute("DELETE FROM holds WHERE rid=?",(rid,))
            return result

    def close_session(self,actor,sid):
        with self.store.tx() as c:
            super().close_session(actor,sid)
            c.execute("DELETE FROM holds WHERE rid IN (SELECT id FROM requests WHERE session_id=?)",(sid,))

    def revoke_permit(self,actor,pid):
        with self.store.tx() as c:
            super().revoke_permit(actor,pid)
            for r in c.execute("SELECT rid FROM holds WHERE pid=?",(pid,)).fetchall():
                row=self._row(c,r[0])
                if row["state"]==State.READY:
                    self._transition(c,row,State.STALE,"HOLD_REVOKED")
            c.execute("DELETE FROM holds WHERE pid=?",(pid,))
