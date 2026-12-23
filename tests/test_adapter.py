from types import SimpleNamespace
import pytest
from agentguard.adapters import CapabilityProfile
from agentguard.adapters.mini_model import MiniModelAdapter
from agentguard.contracts import GuardError
from agentguard.runtime import ManagedRuntime
from agentguard.fixtures import fixture, AGENT, GRANT


def test_capabilities():
    CapabilityProfile("reference",ManagedRuntime.capabilities).require_managed()
    with pytest.raises(GuardError,match="MISSING_MANAGED_CAPABILITIES"):
        CapabilityProfile("sdk-observe-only",frozenset({"admission"})).require_managed()


def test_existing_model_client_contract(tmp_path):
    class Client:
        def chat(self,messages,tools):
            assert {t["function"]["name"] for t in tools}=={"read","write"}
            assert messages[0]["role"]=="system"
            return SimpleNamespace(tool_calls=[SimpleNamespace(id="provider-call",name="write",
                arguments={"resource":"report","content":"test"})],text="",usage={"total_tokens":42},
                finish_reason="tool_calls")
    g=fixture(tmp_path/"adapter.sqlite")
    sid=g.admit(AGENT,GRANT)
    adapter=MiniModelAdapter(Client())
    assert ManagedRuntime(g,AGENT,adapter).start(sid,"test","task")["status"]=="PAUSED"
    assert adapter.last_usage=={"total_tokens":42}
