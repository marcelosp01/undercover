import importlib.util
from pathlib import Path
from typing import get_args

import pytest

from backend import payout
from backend.payout import Line, work_out_payout

POLICY = {
    "plan": "economy",
    "add_ons": [],
    "travelers": ["a", "b", "c"],
    "trip": {"trip_cost": 900},
}


def line(amount, kind="expense", quantity=1, nights=0, hours=0):
    fields = {"description": kind, "kind": kind, "amount": amount}
    return Line.model_validate(
        {**fields, "quantity": quantity, "nights": nights, "hours": hours}
    )


@pytest.mark.parametrize(
    ("benefit", "lines", "others", "add_ons", "expected"),
    [
        ("trip_delay", [line(400, "item", 2)], 0, [], 300),
        ("baggage_delay", [line(400, "electronics")], 0, [], 100),
        ("baggage", [line(900, "electronics")], 0, ["electronics_plus"], 750),
        ("baggage", [line(300, "cash"), line(100, "cash")], 0, [], 0),
        ("trip_delay", [line(900, "hotel", nights=1)], 0, [], 300),
        ("trip_delay", [line(500, "meals_without_receipts", hours=25)], 0, [], 210),
        ("emergency_medical", [line(500)], 200, [], 200),
        ("trip_cancellation", [line(2000)], 0, [], 900),
        ("baggage", [line(50)], 80, [], 0),
    ],
)
def test_the_payout_rules(benefit, lines, others, add_ons, expected):
    policy = {**POLICY, "add_ons": add_ons}
    assert work_out_payout(policy, benefit, lines, others)["payout"] == expected


def test_the_rules_match_the_ones_in_the_lab():
    path = Path(__file__).parents[2] / "labs" / "week2day1_payout.py"
    spec = importlib.util.spec_from_file_location("lab_payout", path)
    assert spec
    assert spec.loader
    lab = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lab)
    lines = [
        line(240, "item"),
        line(900, "electronics"),
        line(150, "cash"),
        line(800, "hotel", nights=2),
        line(300, "meals_without_receipts", hours=30),
    ]
    for plan in ("economy", "premium", "first"):
        policy = {**POLICY, "plan": plan}
        for benefit in get_args(payout.Benefit):
            theirs = [lab.Line(**one.model_dump()) for one in lines]
            assert work_out_payout(policy, benefit, lines, 40) == lab.work_out_payout(
                policy, benefit, theirs, 40
            )


def test_sign_off_follows_the_limit_in_the_settings(monkeypatch):
    lines = [line(800)]
    assert not work_out_payout(POLICY, "emergency_medical", lines, 0)["needs_sign_off"]
    monkeypatch.setattr(payout, "approval_limit", lambda: 500.0)
    assert work_out_payout(POLICY, "emergency_medical", lines, 0)["needs_sign_off"]


def test_the_payout_operation_uses_the_claims_policy(client):
    body = {
        "benefit": "baggage",
        "lines": [line(100, "item").model_dump()],
        "paid_by_others": 0,
    }
    result = client.post("/api/claims/CLM-1001/payout", json=body)
    assert result.status_code == 200
    assert set(result.json()) == {"calculation", "payout", "needs_sign_off"}
    assert client.post("/api/claims/CLM-0/payout", json=body).status_code == 404
