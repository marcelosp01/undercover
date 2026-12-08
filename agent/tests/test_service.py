import threading

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

from agent import __main__ as cli
from agent import harness, service
from agent.stub import StubModel, tool_call
from agent.tests.conftest import (
    decision_args,
    get,
    scripted,
    sign_off,
    steps,
)
from backend import agent_service


@pytest.fixture(autouse=True)
def agent(monkeypatch):
    """Join the backend to the agent's service, in this process, on the stub."""
    monkeypatch.setenv("UNDERCOVER_STUB", "1")
    client = TestClient(service.app)
    monkeypatch.setattr(agent_service, "client", lambda: client)
    yield client
    finish()


def finish():
    for job in list(service.jobs):
        job.join(timeout=30)
    assert service.working() == []


def paid(backend, claim_id):
    return sum(step.startswith("Paid") for step in steps(backend, claim_id))


def test_a_sign_off_reaches_the_service_which_pays_once(backend, agent):
    harness.work_claim("CLM-1002", StubModel())
    sign_off(backend, "CLM-1002")
    finish()
    assert get(backend, "CLM-1002")["state"] == "decided"
    agent.post("/claims/CLM-1002/resume")
    finish()
    assert paid(backend, "CLM-1002") == 1


def test_with_the_service_unreachable_the_next_run_pays(backend, monkeypatch):
    harness.work_claim("CLM-1002", StubModel())

    def unreachable(request):
        raise httpx.ConnectError("refused", request=request)

    down = httpx.Client(
        base_url="http://agent", transport=httpx.MockTransport(unreachable)
    )
    monkeypatch.setattr(agent_service, "client", lambda: down)
    assert sign_off(backend, "CLM-1002").status_code == 200
    assert get(backend, "CLM-1002")["payment"] is None

    run = backend.post("/api/runs", json={"cap": 1}).json()
    harness.run_queue(run["id"], StubModel())
    assert get(backend, "CLM-1002")["state"] == "decided"


class Held(StubModel):
    """Approves over the limit, then waits before ending, to be signed off first."""

    reached: threading.Event
    release: threading.Event

    model_config = {"arbitrary_types_allowed": True}

    def claim_reply(self, messages):
        if len(messages) == 2:
            return tool_call("record_decision", **decision_args("approve", 1150))
        self.reached.set()
        assert self.release.wait(timeout=30)
        return AIMessage(content="Done.")


def test_a_resume_that_arrives_while_the_claim_is_worked_waits_for_it(backend):
    llm = Held(reached=threading.Event(), release=threading.Event())
    worker = threading.Thread(target=harness.work_claim, args=("CLM-1002", llm))
    worker.start()
    assert llm.reached.wait(timeout=30)
    sign_off(backend, "CLM-1002")
    assert get(backend, "CLM-1002")["payment"] is None
    llm.release.set()
    worker.join(timeout=30)
    finish()
    assert get(backend, "CLM-1002")["state"] == "decided"
    assert paid(backend, "CLM-1002") == 1


def test_the_service_works_the_queue_and_one_claim(backend):
    run = backend.post("/api/runs", json={"cap": 1}).json()
    assert backend.post(f"/api/runs/{run['id']}/start").status_code == 200
    finish()
    assert backend.get("/api/runs/latest").json()["status"] == "complete"
    backend.post("/api/claims/CLM-1004/run")
    finish()
    assert get(backend, "CLM-1004")["state"] == "decided"


def test_one_queue_run_at_a_time_and_the_command_line_stands_aside(
    backend, agent, capsys
):
    release = threading.Event()

    def hold():
        release.wait(timeout=30)

    service.start(service.QUEUE, hold)
    assert agent.get("/health").json() == {"working": True}
    assert agent.post("/runs/1").status_code == 409
    with pytest.raises(SystemExit):
        cli.main(["--max-claims", "1"])
    assert "service is working" in capsys.readouterr().err
    release.set()


def test_a_scripted_claim_over_the_limit_is_held(backend):
    llm = scripted(
        tool_call("record_decision", **decision_args("approve", 1001)),
        AIMessage(content="Done."),
    )
    harness.work_claim("CLM-1001", llm)
    assert get(backend, "CLM-1001")["state"] == "awaiting_sign_off"


def test_the_service_serves_on_the_address_in_the_environment(monkeypatch):
    served = {}
    monkeypatch.setenv("UNDERCOVER_AGENT", "http://127.0.0.1:8099")
    monkeypatch.setattr(service.uvicorn, "run", lambda app, **kw: served.update(kw))
    monkeypatch.setattr(service.truststore, "inject_into_ssl", lambda: None)
    service.main()
    assert served == {"host": "127.0.0.1", "port": 8099}
