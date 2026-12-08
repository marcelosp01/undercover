from fastapi.testclient import TestClient

from backend import main
from backend.main import app


def test_run_lifecycle_and_todos(client):
    assert client.get("/api/runs/latest").json() is None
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
        json={"summary": "Done.", "status": "incomplete"},
    ).json()
    assert finished["status"] == "incomplete"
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


def take(client, run_id, claim_id):
    url = f"/api/runs/{run_id}/claims"
    return client.post(url, json={"claim_id": claim_id})


def finish(client, run_id):
    url = f"/api/runs/{run_id}/finish"
    return client.post(url, json={"summary": "Done.", "status": "complete"})


def test_an_unfinished_run_is_returned_to_be_finished(client):
    assert client.post("/api/runs", json={"cap": 0}).status_code == 422
    first = client.post("/api/runs", json={"cap": 2}).json()
    again = client.post("/api/runs", json={"cap": 9}).json()
    assert (again["id"], again["cap"]) == (first["id"], 2)


def test_the_backend_holds_the_cap(client):
    run_id = client.post("/api/runs", json={"cap": 1}).json()["id"]
    assert take(client, run_id, "CLM-1001").json()["claims"] == ["CLM-1001"]
    assert take(client, run_id, "CLM-1001").status_code == 200
    assert take(client, run_id, "CLM-1002").status_code == 409
    assert take(client, 99, "CLM-1002").status_code == 404
    assert client.get(f"/api/runs/{run_id}").json()["claims"] == ["CLM-1001"]


def test_a_run_is_not_complete_with_claims_missed_inside_the_cap(client):
    run_id = client.post("/api/runs", json={"cap": 2}).json()["id"]
    client.post("/api/claims/CLM-1001/start")
    take(client, run_id, "CLM-1001")
    refused = finish(client, run_id)
    assert refused.status_code == 409
    assert "CLM-1002" in refused.json()["detail"]
    client.post("/api/claims/CLM-1002/start")
    take(client, run_id, "CLM-1002")
    assert finish(client, run_id).json()["missed"] == []


def test_a_backend_restart_leaves_open_claims_and_runs_as_they_were(client):
    client.post("/api/claims/CLM-1001/start")
    client.post("/api/runs", json={"cap": 1})
    with TestClient(app):
        pass
    assert client.get("/api/runs/latest").json()["status"] == "running"
    claim = client.get("/api/claims/CLM-1001").json()
    assert (claim["state"], claim["attempts"]) == ("in_progress", 0)
    waiting = client.get("/api/claims/in-progress").json()
    assert [c["claim_id"] for c in waiting] == ["CLM-1001"]


def test_start_run_and_run_claim_launch_the_agent(client, monkeypatch):
    launched = []
    monkeypatch.setattr(main, "launch_queue", lambda *args: launched.append(args))
    monkeypatch.setattr(main, "launch_claim", lambda *args: launched.append(args))
    run = client.post("/api/runs", json={"cap": 3}).json()
    assert client.post(f"/api/runs/{run['id']}/start").json() == {"status": "started"}
    assert client.post("/api/claims/CLM-1001/run").status_code == 200
    assert launched == [(run["id"],), ("CLM-1001",)]
    client.post("/api/claims/CLM-1002/start")
    assert client.post("/api/claims/CLM-1002/run").status_code == 409
    assert client.post("/api/runs/99/start").status_code == 404


def test_launchers_call_the_agent(monkeypatch):
    calls = []
    monkeypatch.setattr("agent.harness.run_queue", lambda *args: calls.append(args))
    monkeypatch.setattr("agent.harness.work_claim", lambda *args: calls.append(args))
    main.launch_queue(1)
    main.launch_claim("CLM-1001")
    assert calls == [(1,), ("CLM-1001",)]
