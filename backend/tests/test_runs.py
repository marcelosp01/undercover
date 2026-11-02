from fastapi.testclient import TestClient

from backend import main
from backend.main import app


def test_run_lifecycle_and_todos(client):
    assert client.get("/api/runs/latest").status_code == 404
    run = client.post("/api/runs", json={"cap": 5}).json()
    assert run["status"] == "running"
    items = [
        {"text": "CLM-1001", "status": "in_progress"},
        {"text": "CLM-1002", "status": "todo"},
    ]
    saved = client.put(f"/api/runs/{run['id']}/todos", json={"items": items})
    assert saved.json()["todos"] == items
    items[0]["status"] = "done"
    client.put(f"/api/runs/{run['id']}/todos", json={"items": items})
    finished = client.post(
        f"/api/runs/{run['id']}/finish",
        json={"summary": "Done.", "status": "complete", "missed": []},
    ).json()
    assert finished["status"] == "complete"
    latest = client.get("/api/runs/latest").json()
    assert latest["summary"] == "Done."
    assert latest["todos"][0]["status"] == "done"


def test_todo_status_is_checked(client):
    run = client.post("/api/runs", json={"cap": 1}).json()
    bad = client.put(
        f"/api/runs/{run['id']}/todos",
        json={"items": [{"text": "x", "status": "finished"}]},
    )
    assert bad.status_code == 422


def test_one_run_at_a_time_and_cap_is_positive(client):
    assert client.post("/api/runs", json={"cap": 0}).status_code == 422
    client.post("/api/runs", json={"cap": 1})
    assert client.post("/api/runs", json={"cap": 1}).status_code == 409


def test_a_new_run_recovers_claims_left_in_progress(client):
    client.post("/api/claims/CLM-1001/start")
    client.post("/api/runs", json={"cap": 1})
    claim = client.get("/api/claims/CLM-1001").json()
    assert claim["state"] == "waiting"
    assert claim["attempts"] == 1


def test_restart_cleans_up(client):
    client.post("/api/claims/CLM-1001/start")
    client.post("/api/runs", json={"cap": 1})
    client.post("/api/claims/CLM-1002/start")
    with TestClient(app):
        pass
    assert client.get("/api/runs/latest").json()["status"] == "failed"
    assert client.get("/api/claims/CLM-1002").json()["state"] == "waiting"


def test_start_run_and_run_claim_launch_the_agent(client, monkeypatch):
    launched = []
    monkeypatch.setattr(main, "launch_queue", lambda *args: launched.append(args))
    monkeypatch.setattr(main, "launch_claim", lambda *args: launched.append(args))
    run = client.post("/api/runs", json={"cap": 3}).json()
    assert client.post(f"/api/runs/{run['id']}/start").json() == {"status": "started"}
    assert client.post("/api/claims/CLM-1001/run").status_code == 200
    assert launched == [(run["id"], 3), ("CLM-1001",)]
    client.post("/api/claims/CLM-1002/start")
    assert client.post("/api/claims/CLM-1002/run").status_code == 409
    assert client.post("/api/runs/99/start").status_code == 404


def test_launchers_call_the_agent(monkeypatch):
    calls = []
    monkeypatch.setattr("agent.main.run_queue", lambda *args: calls.append(args))
    monkeypatch.setattr("agent.main.run", lambda *args: calls.append(args))
    main.launch_queue(1, 5)
    main.launch_claim("CLM-1001")
    assert calls == [(1, 5), ("CLM-1001", "claim-CLM-1001")]
