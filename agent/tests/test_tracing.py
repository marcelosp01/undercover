import pytest

from agent import claim, harness
from agent.stub import StubModel
from agent.tests.conftest import Flaky


class Client:
    flushed = 0

    def flush(self):
        Client.flushed += 1


def test_without_keys_nothing_is_traced():
    with harness.tracing("CLM-1001-abc") as config:
        assert config == {"callbacks": []}


def test_a_claims_work_goes_in_one_session_named_after_its_thread(backend, monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    sessions = []
    monkeypatch.setattr(harness, "get_client", Client)
    monkeypatch.setattr(harness, "CallbackHandler", lambda: None)
    real = harness.tracing

    def spy(thread_id, *callbacks):
        sessions.append(thread_id)
        return real(thread_id, *callbacks)

    monkeypatch.setattr(claim, "tracing", spy)
    with real("CLM-1001-abc") as config:
        assert config.get("metadata") == {"langfuse_session_id": "CLM-1001-abc"}
    assert Client.flushed == 1

    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY")
    claim.run("CLM-1001", StubModel())
    assert sessions == [backend.get("/api/claims/CLM-1001").json()["thread_id"]]
    assert sessions[0].startswith("CLM-1001-")


def test_a_failed_claim_starts_its_next_attempt_on_a_new_thread(backend):
    def thread():
        return backend.get("/api/claims/CLM-1001").json()["thread_id"]

    with pytest.raises(TimeoutError):
        claim.run("CLM-1001", Flaky(failures={"CLM-1001": 99}))
    first = thread()
    claim.run("CLM-1001", StubModel())
    assert thread() != first
