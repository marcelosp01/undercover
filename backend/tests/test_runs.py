from fastapi.testclient import TestClient

from backend.main import app
from backend.tests.conftest import approve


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


def test_start_run_and_run_claim_go_to_the_agent(client, agent):
    run = client.post("/api/runs", json={"cap": 3}).json()
    assert client.post(f"/api/runs/{run['id']}/start").json() == {"status": "started"}
    assert client.post("/api/claims/CLM-1001/run").status_code == 200
    assert agent.asked == [f"/runs/{run['id']}", "/claims/CLM-1001/run"]
    client.post("/api/claims/CLM-1002/start")
    assert client.post("/api/claims/CLM-1002/run").status_code == 409
    assert client.post("/api/runs/99/start").status_code == 404


def test_the_agent_refusing_or_being_down_is_reported(client, agent):
    run = client.post("/api/runs", json={"cap": 3}).json()
    agent.status = 409
    refused = client.post(f"/api/runs/{run['id']}/start")
    assert (refused.status_code, refused.json()["detail"]) == (
        409,
        "A run is already going",
    )
    agent.down = True
    assert client.post("/api/claims/CLM-1001/run").status_code == 503


def test_the_agents_status_is_up_working_or_down(client, agent):
    assert client.get("/api/agent").json() == {"up": True, "working": False}
    agent.working = True
    assert client.get("/api/agent").json() == {"up": True, "working": True}
    agent.down = True
    assert client.get("/api/agent").json() == {"up": False, "working": False}


def test_a_sign_off_is_saved_and_then_sent_to_the_agent(client, agent):
    approve(client, "CLM-1001", 1250)
    client.post("/api/claims/CLM-1001/sign-off", json={"handler_id": "HND-01"})
    assert agent.asked == ["/claims/CLM-1001/resume"]


def test_a_sign_off_stands_when_the_agent_cannot_be_reached(client, agent):
    approve(client, "CLM-1001", 1250)
    agent.down = True
    url = "/api/claims/CLM-1001/sign-off"
    assert client.post(url, json={"handler_id": "HND-01"}).status_code == 200
    claim = client.get("/api/claims/CLM-1001").json()
    assert (claim["signed_off_by"], claim["state"]) == ("HND-01", "in_progress")
