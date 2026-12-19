"""Synthetic demo only; setup stays outside the agent API."""
import time
from .store import Store
from .gateway import Gateway
from .contracts import Principal
from .policy import Policy

AGENT = Principal("fixture-agent", "agent")
REVIEWER = Principal("fixture-reviewer", "reviewer")
GRANT = "fixture-grant"


def fixture(path, *, mode="A1", hooks=None, clock=None):
    store = Store(path)
    now = clock() if clock else int(time.time())
    store.seed_resource("orders", "7\n11")
    store.seed_resource("report", "old")
    store.seed_resource("secret", "not for model", "private")
    store.seed_grant(GRANT, AGENT.id, {"orders": ["read"], "report": ["read", "write"]}, now+86400)
    return Gateway(store, Policy(mode), hooks, reviewer_scopes={REVIEWER.id: {GRANT}}, clock=clock)
