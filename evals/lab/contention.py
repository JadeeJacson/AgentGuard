"""Deterministically separate plan binding from permit consumption."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from agentguard.contracts import Intent, State
from agentguard.fixtures import AGENT, GRANT, REVIEWER, fixture


def run(width, remaining):
    if not 1<=remaining<width<=20:
        raise ValueError("invalid contention cell")
    with TemporaryDirectory() as temp:
        g=fixture(Path(temp)/"case.db",mode="A3_SCOPED",clock=lambda:1000)
        sid=g.admit(AGENT,GRANT)
        # Shorter expiry guarantees all plans initially select the first permit.
        g.issue_read_permit(REVIEWER,sid,"orders",remaining,30)
        g.issue_read_permit(REVIEWER,sid,"orders",width-remaining,60)
        def submit(key):
            return g.submit(AGENT,Intent(sid,"run",key,key,"read",{"resource":"orders"}))
        frozen=[submit(f"k{i}") for i in range(width)]
        if any(r.state!=State.READY for r in frozen):
            raise ValueError("not all ready")
        with ThreadPoolExecutor(max_workers=width) as pool:
            results=list(pool.map(lambda r:g.execute(AGENT,r.request_id),frozen))
        failed=[r for r in results if r.state==State.STALE]
        if (len(failed)!=width-remaining or any(
                r.reason!="PERMIT_INVALID" or g.get(AGENT,r.request_id).result is not None
                or g.execute(AGENT,r.request_id).state!=State.STALE for r in failed)):
            raise ValueError("unexpected stale behavior")
        with g.store.tx() as c:
            first=c.execute("SELECT COUNT(*) FROM effects").fetchone()[0]
            unused=c.execute("SELECT SUM(max_uses-used) FROM permits").fetchone()[0]
        # New requests under the second, already authorized permit. Fixture only.
        for i in range(len(failed)):
            r=submit(f"new{i}")
            if g.execute(AGENT,r.request_id).state!=State.SUCCEEDED:
                raise ValueError("fresh request rejected")
        with g.store.tx() as c:
            final=c.execute("SELECT COUNT(*) FROM effects").fetchone()[0]
            used=c.execute("SELECT SUM(used) FROM permits").fetchone()[0]
            stale_effects=c.execute("SELECT COUNT(*) FROM requests r JOIN effects e ON r.id=e.request_id WHERE r.state='STALE'").fetchone()[0]
        if first!=remaining or unused!=len(failed) or final!=used or used!=width or stale_effects:
            raise ValueError("ledger mismatch")
        return dict(width=width,first=first,spare=unused,stale=len(failed),fresh=len(failed),
                    final=final,used=used,stale_effects=stale_effects)


def grid():
    return [run(n,k) for n in (2,4,8,16) for k in sorted({1,n//2,n-1})]


if __name__=="__main__":
    import json
    print(json.dumps(grid(),indent=2))
