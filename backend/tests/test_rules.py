from backend.tests.conftest import approve


def decide(client, claim_id, decision, payout):
    client.post(f"/api/claims/{claim_id}/start")
    return client.post(
        f"/api/claims/{claim_id}/decision",
        json={
            "decision": decision,
            "payout": payout,
            "explanation": "Because.",
            "policy_section": "Policy wording section 9",
        },
    )


def state(client, claim_id):
    return client.get(f"/api/claims/{claim_id}").json()["state"]


def pay(client, claim_id, amount):
    return client.post(f"/api/claims/{claim_id}/payment", json={"amount": amount})


def test_state_transitions(client):
    assert state(client, "CLM-1001") == "waiting"
    client.post("/api/claims/CLM-1001/start")
    assert state(client, "CLM-1001") == "in_progress"
    assert decide(client, "CLM-1002", "decline", 0).json()["state"] == "decided"
    assert approve(client, "CLM-1003", 1250).json()["state"] == "awaiting_sign_off"
    assert approve(client, "CLM-1004", 200).json()["state"] == "in_progress"
    assert pay(client, "CLM-1004", 200).json()["state"] == "decided"


def test_over_limit_payment_is_blocked_until_sign_off(client):
    approve(client, "CLM-1001", 1250)
    blocked = pay(client, "CLM-1001", 1250)
    assert blocked.status_code == 409
    assert client.get("/api/claims/CLM-1001").json()["payment"] is None
    assert client.post(
        "/api/claims/CLM-1001/sign-off", json={"handler_id": "HND-01"}
    ).json() == {"state": "in_progress"}
    assert pay(client, "CLM-1001", 1250).status_code == 200
    claim = client.get("/api/claims/CLM-1001").json()
    assert claim["state"] == "decided"
    assert claim["payment"]["amount"] == 1250
    assert claim["payment"]["signed_off_by"] == "HND-01"
    assert claim["payment"]["signed_off_at"] == claim["signed_off_at"]


def test_limit_boundary(client):
    approve(client, "CLM-1001", 1000.00)
    assert pay(client, "CLM-1001", 1000.00).status_code == 200
    approve(client, "CLM-1002", 1000.01)
    assert pay(client, "CLM-1002", 1000.01).status_code == 409


def test_payment_refusals(client):
    assert pay(client, "CLM-0", 10).status_code == 404
    decide(client, "CLM-1001", "decline", 0)
    assert pay(client, "CLM-1001", 10).status_code == 409
    decide(client, "CLM-1002", "refer", 0)
    assert pay(client, "CLM-1002", 10).status_code == 409
    approve(client, "CLM-1003", 200)
    assert pay(client, "CLM-1003", 199).status_code == 409
    assert pay(client, "CLM-1003", 200).status_code == 200
    assert pay(client, "CLM-1003", 201).status_code == 409


def test_sign_off_refusals(client):
    approve(client, "CLM-1001", 1250)
    unknown = client.post("/api/claims/CLM-1001/sign-off", json={"handler_id": "HND-9"})
    assert unknown.status_code == 409
    approve(client, "CLM-1002", 200)
    small = client.post("/api/claims/CLM-1002/sign-off", json={"handler_id": "HND-01"})
    assert small.status_code == 409


def test_a_second_decision_is_refused(client):
    assert decide(client, "CLM-1001", "decline", 0).status_code == 200
    again = decide(client, "CLM-1001", "approve", 50)
    assert again.status_code == 409
    claim = client.get("/api/claims/CLM-1001").json()
    assert claim["decision"]["decision"] == "decline"


def test_a_repeated_decision_or_payment_counts_as_done(client):
    first = approve(client, "CLM-1001", 200).json()
    again = approve(client, "CLM-1001", 200)
    assert again.status_code == 200
    assert again.json()["decision"] == first["decision"]
    paid = pay(client, "CLM-1001", 200).json()
    repeat = pay(client, "CLM-1001", 200)
    assert repeat.status_code == 200
    assert repeat.json()["payment"] == paid["payment"]
    assert [s["text"] for s in repeat.json()["steps"]].count("Paid $200.00") == 1
    assert approve(client, "CLM-1001", 201).status_code == 409


def test_payout_must_match_the_decision(client):
    assert decide(client, "CLM-1001", "approve", 0).status_code == 422
    assert decide(client, "CLM-1001", "decline", 10).status_code == 422


def test_start_needs_a_waiting_claim(client):
    assert client.post("/api/claims/CLM-1001/start").status_code == 200
    assert client.post("/api/claims/CLM-1001/start").status_code == 409
    assert client.post("/api/claims/CLM-0/start").status_code == 404


def test_fail_claim_twice_leaves_it_for_a_handler(client):
    client.post("/api/claims/CLM-1001/start")
    first = client.post("/api/claims/CLM-1001/fail", json={"reason": "timeout"})
    assert first.json() == {"state": "waiting"}
    client.post("/api/claims/CLM-1001/start")
    second = client.post("/api/claims/CLM-1001/fail", json={"reason": "timeout"})
    assert second.json() == {"state": "needs_handler"}
    assert client.post("/api/claims/CLM-1001/start").status_code == 409
    steps = client.get("/api/claims/CLM-1001").json()["steps"]
    assert "Attempt 2 failed: timeout" in steps[-1]["text"]


def test_fail_claim_keeps_an_existing_decision(client):
    approve(client, "CLM-1001", 200)
    failed = client.post("/api/claims/CLM-1001/fail", json={"reason": "crash"})
    assert failed.json() == {"state": "in_progress"}
    claim = client.get("/api/claims/CLM-1001").json()
    assert claim["attempts"] == 0
    assert claim["decision"]["payout"] == 200


def test_steps(client):
    client.post("/api/claims/CLM-1001/steps", json={"kind": "read", "text": "Read it"})
    steps = client.get("/api/claims/CLM-1001").json()["steps"]
    assert [(s["kind"], s["text"]) for s in steps] == [("read", "Read it")]
