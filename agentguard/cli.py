"""Executable offline demo, no API key, no real file/command tools."""
import argparse
import json
import os
import tempfile
from pathlib import Path
from .fixtures import fixture, AGENT, REVIEWER, GRANT
from .runtime import ManagedRuntime, ScriptedModel
from .gateway import Gateway
from .store import Store


def demo():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)/"demo.sqlite"
        gateway = fixture(path)
        sid = gateway.admit(AGENT, GRANT)
        first = ManagedRuntime(gateway, AGENT, ScriptedModel()).start(sid, "demo", "Sum orders")
        print("pause:", json.dumps(first))
        gateway = Gateway(Store(path), reviewer_scopes={REVIEWER.id: {GRANT}})
        preview = gateway.preview(REVIEWER, first["request_id"])
        print("review:", preview["before"], "->", preview["plan"]["args"]["content"])
        gateway.review(REVIEWER, first["request_id"], first["plan_digest"], True)
        final = ManagedRuntime(gateway, AGENT, ScriptedModel()).resume(sid, "demo")
        print("resume:", json.dumps(final))
        with gateway.store.tx() as c:
            value = c.execute("SELECT content,version FROM resources WHERE id='report'").fetchone()
            effects = c.execute("SELECT COUNT(*) FROM effects WHERE tool='write'").fetchone()[0]
        print("verified:", dict(value), "write_effects:", effects)
        if final["status"] != "DONE" or value["content"] != "total=18" or effects != 1:
            raise SystemExit(1)


def serve_demo(db, port, mode):
    """Loopback-only demonstration. Requires explicit local credentials."""
    from .service import create_app
    import uvicorn
    agent_token = os.environ.get("AGENTGUARD_AGENT_TOKEN","")
    reviewer_token = os.environ.get("AGENTGUARD_REVIEWER_TOKEN","")
    if (not agent_token or not reviewer_token or agent_token == reviewer_token
        or any(len(x)<24 or not x.isascii() for x in (agent_token,reviewer_token))):
        raise SystemExit("Set two different 24+ character ASCII demo bearer tokens in the environment.")
    if not db.exists():
        gateway = fixture(db,mode=mode)
    else:
        from .policy import Policy
        gateway = Gateway(Store(db),Policy(mode), reviewer_scopes={REVIEWER.id:{GRANT}})
        with gateway.store.tx() as c:
            if not c.execute("SELECT 1 FROM grants WHERE id=? AND owner=?", (GRANT,AGENT.id)).fetchone():
                raise SystemExit("Not an initialized AgentGuard demo fixture database.")
    uvicorn.run(create_app(gateway,{agent_token:AGENT,reviewer_token:REVIEWER}),
                host="127.0.0.1",port=port,access_log=False)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["demo","serve-demo"])
    parser.add_argument("--db",type=Path)
    parser.add_argument("--port",type=int,default=8765)
    parser.add_argument("--policy",choices=["A0","A1","A2_SHADOW","A3_SCOPED"],default="A1")
    args=parser.parse_args()
    if args.command=="demo":
        demo()
    elif args.db is None:
        parser.error("serve-demo requires --db with a dedicated fixture database path")
    else:
        serve_demo(args.db,args.port,args.policy)


if __name__ == "__main__":
    main()
