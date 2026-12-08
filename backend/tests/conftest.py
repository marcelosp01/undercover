import httpx
import pytest
from fastapi.testclient import TestClient

from backend import agent_service
from backend.db import seed
from backend.main import app


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    """Give every test its own freshly seeded database."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "test.db"))
    seed()


class AgentStandIn:
    """Records what the backend asks of the agent, and answers as told."""

    def __init__(self):
        self.asked = []
        self.working = False
        self.down = False
        self.status = 202

    def handle(self, request):
        if self.down:
            raise httpx.ConnectError("refused", request=request)
        if request.url.path == "/health":
            return httpx.Response(200, json={"working": self.working})
        self.asked.append(request.url.path)
        return httpx.Response(self.status, json={"detail": "A run is already going"})


@pytest.fixture(autouse=True)
def agent(monkeypatch):
    """Keep the backend away from a real agent service."""
    stand_in = AgentStandIn()
    transport = httpx.MockTransport(stand_in.handle)
    made = httpx.Client(base_url="http://agent", transport=transport)
    monkeypatch.setattr(agent_service, "client", lambda: made)
    return stand_in


@pytest.fixture
def client():
    return TestClient(app)


def approve(client, claim_id, payout, section="Policy wording section 3"):
    """Start a claim and record an approval on it."""
    client.post(f"/api/claims/{claim_id}/start")
    return client.post(
        f"/api/claims/{claim_id}/decision",
        json={
            "decision": "approve",
            "payout": payout,
            "explanation": "Covered.",
            "policy_section": section,
        },
    )
