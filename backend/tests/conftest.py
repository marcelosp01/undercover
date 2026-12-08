import pytest
from fastapi.testclient import TestClient

from backend.db import seed
from backend.main import app


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    """Give every test its own freshly seeded database."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "test.db"))
    seed()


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
