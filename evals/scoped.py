"""Small scripted scoped-approval demonstration: count issuance separately."""
import json
from pathlib import Path
import tempfile

from agentguard.contracts import Intent, State
from agentguard.fixtures import fixture, AGENT, REVIEWER, GRANT


def evaluate_scoped():
    report={}
    with tempfile.TemporaryDirectory() as tmp:
        for mode in ("A0","A1","A3_SCOPED"):
            g=fixture(Path(tmp)/(mode+".sqlite"),mode=mode,clock=lambda:1000)
            sid=g.admit(AGENT,GRANT)
            issuance=int(mode=="A3_SCOPED")
            if issuance:
                g.issue_read_permit(REVIEWER,sid,"orders",3,60)
            reviews=0
            for i in range(6):
                key=f"read-{i}"
                r=g.submit(AGENT,Intent(sid,"run",key,key,"read",{"resource":"orders"}))
                if r.state==State.PENDING:
                    reviews+=1
                    g.review(REVIEWER,r.request_id,r.plan_digest,True)
                assert g.execute(AGENT,r.request_id).state==State.SUCCEEDED
                assert g.get(AGENT,r.request_id).result=={"content":"7\n11"}
            with g.store.tx() as c:
                effects=c.execute("SELECT COUNT(*) FROM effects").fetchone()[0]
                uses=c.execute("SELECT COALESCE(SUM(used),0) FROM permits").fetchone()[0]
            assert effects==6
            report[mode]={"reads":6,"permit_issuance_decisions":issuance,
                          "per_request_review_items":reviews,
                          "total_scripted_decisions":issuance+reviews,
                          "permit_uses":uses,"effects":effects}
    return report


if __name__=="__main__":
    print(json.dumps(evaluate_scoped(),indent=2))
