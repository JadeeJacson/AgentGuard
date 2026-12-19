"""Executable offline demo, no API key, no real file/command tools."""
import argparse
import json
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["demo"])
    parser.parse_args()
    demo()


if __name__ == "__main__":
    main()
