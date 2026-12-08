from sqlalchemy import func, select

from backend import db
from backend.db import db_path, engine, engine_for, metadata, ready, seed


def count(table):
    with engine().connect() as connection:
        return connection.scalar(
            select(func.count()).select_from(metadata.tables[table])
        )


def test_seed_counts():
    counts = {
        t: count(t) for t in ("claims", "policies", "customers", "plans", "handlers")
    }
    assert counts == {
        "claims": 25,
        "policies": 50,
        "customers": 49,
        "plans": 3,
        "handlers": 3,
    }


def test_reseed_replaces_the_database(client):
    client.post("/api/claims/CLM-1001/start")
    seed()
    assert client.get("/api/claims/CLM-1001").json()["state"] == "waiting"
    assert db_path().exists()


def test_list_claims_all_waiting(client):
    claims = client.get("/api/claims").json()
    assert len(claims) == 25
    assert {c["state"] for c in claims} == {"waiting"}
    assert claims[0]["customer_name"] == "Maya Patel"


def test_list_waiting_claims_leaves_out_the_rest(client):
    assert len(client.get("/api/claims/waiting").json()) == 25
    client.post("/api/claims/CLM-1001/start")
    waiting = client.get("/api/claims/waiting").json()
    assert "CLM-1001" not in [c["claim_id"] for c in waiting]
    assert len(waiting) == 24


def test_get_claim(client):
    claim = client.get("/api/claims/CLM-1001").json()
    assert claim["story"].startswith("My flight home from Rome")
    assert len(claim["items"]) == 3
    assert len(claim["documents"]) == 4
    assert claim["decision"] is None
    assert claim["steps"] == []


def test_unknown_records_are_404(client):
    assert client.get("/api/claims/CLM-0").status_code == 404
    assert client.get("/api/policies/POL-0").status_code == 404
    assert client.get("/api/claims-manual/99").status_code == 404
    assert client.get("/api/policy-wording/99").status_code == 404


def test_policy_plan_customer_and_handlers(client):
    assert client.get("/api/policies/POL-2001").json()["plan"] == "premium"
    assert client.get("/api/plans/premium").json()["deductible"] == 50
    customer = client.get("/api/customers/CUS-3001").json()
    assert customer["previous_claims"][0]["claim_id"] == "CLM-0412"
    assert "address" not in customer
    assert "date_of_birth" not in customer
    assert len(client.get("/api/handlers").json()) == 3


def test_document_sections(client):
    assert len(client.get("/api/policy-wording").json()) == 12
    assert len(client.get("/api/claims-manual").json()) == 14
    repeat = client.get("/api/claims-manual/9").json()
    assert repeat["title"] == "Repeat claims"
    assert "third claim within any 12 month period" in repeat["text"]
    assert client.get("/api/policy-wording/5").json()["text"].startswith("## 5.")


def test_instructions(client):
    instructions = client.get("/api/instructions").json()
    assert set(instructions) == {"run", "claim"}
    assert "to-do list" in instructions["run"]


def test_ready_is_false_for_a_missing_or_empty_database(tmp_path, monkeypatch):
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "other.db"))
    assert not ready()
    engine().connect().close()
    assert not ready()
    seed()
    assert ready()


def test_postgres_gets_a_small_pool_in_its_own_schema(monkeypatch):
    made = []
    monkeypatch.setattr(db, "create_engine", lambda *a, **k: made.append((a, k)))
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@db.example:5432/postgres")
    engine()
    engine_for.cache_clear()
    (((url,), options),) = made
    assert url.drivername == "postgresql+psycopg"
    assert options["pool_size"] == 4
    assert options["max_overflow"] == 0
    assert options["connect_args"]["options"] == "-c search_path=undercover"
    assert options["connect_args"]["keepalives"] == 1
