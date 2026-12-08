"""UnderCover's payout rules for an approved claim.

The rules come from section 10 of the policy wording, the plan limits in data/plans.json
and sections 6, 7 and 10 of the claims manual.
"""

from math import ceil, inf
from typing import Any, Literal, TypedDict

from pydantic import BaseModel, Field

from backend.db import approval_limit, load

CASH_LIMIT = 100.0
HOTEL_NIGHT_LIMIT = 350.0

Benefit = Literal[
    "trip_cancellation",
    "trip_interruption",
    "trip_delay",
    "baggage_delay",
    "baggage",
    "passport",
    "emergency_medical",
]

BENEFIT_MAXIMUM = {
    "trip_cancellation": "trip_cancellation_max",
    "trip_interruption": "trip_cancellation_max",
    "trip_delay": "trip_delay_max",
    "baggage_delay": "baggage_delay_max",
    "baggage": "baggage_max",
    "passport": "passport_max",
    "emergency_medical": "emergency_medical_max",
}


class Line(BaseModel):
    """One covered item or expense on a claim."""

    description: str
    amount: float = Field(ge=0)
    quantity: int = Field(ge=1)
    kind: Literal[
        "item", "electronics", "cash", "expense", "hotel", "meals_without_receipts"
    ]
    nights: int = Field(ge=0)
    hours: float = Field(ge=0)


class Step(TypedDict):
    """One line of the calculation."""

    step: str
    amount: float


class Payout(TypedDict):
    """The payout on a claim and the calculation behind it."""

    calculation: list[Step]
    payout: float
    needs_sign_off: bool


def step(description: str, amount: float) -> Step:
    """Make one line of the calculation, rounded to the cent."""
    return {"step": description, "amount": round(amount, 2)}


def limit_for(line: Line, policy: dict[str, Any], plan: dict[str, Any]) -> float:
    """Return the most UnderCover pays for one line, or infinity with no limit."""
    travelers = len(policy["travelers"])
    match line.kind:
        case "item":
            return plan["per_item_limit"] * line.quantity
        case "electronics":
            add_ons = {a["add_on"]: a for a in load("plans")["add_ons"]}
            per_item = (
                add_ons["electronics_plus"]["electronics_per_item_limit"]
                if "electronics_plus" in policy["add_ons"]
                else plan["per_item_limit"]
            )
            return per_item * line.quantity
        case "hotel":
            return HOTEL_NIGHT_LIMIT * ceil(travelers / 2) * line.nights
        case "meals_without_receipts":
            allowance = load("company")["meal_allowance_without_receipts"]["amount"]
            return allowance * travelers * ceil(line.hours / 24)
        case _:
            return inf


def eligible_amount(line: Line, policy: dict[str, Any], plan: dict[str, Any]) -> Step:
    """Return the amount claimed on a line, or its limit if that is lower."""
    limit = limit_for(line, policy, plan)
    if line.amount > limit:
        return step(f"{line.description}, limited to ${limit:,.2f}", limit)
    return step(line.description, line.amount)


def work_out_payout(
    policy: dict[str, Any], benefit: Benefit, lines: list[Line], paid_by_others: float
) -> Payout:
    """Work out the payout on an approved claim, following section 10 of the wording."""
    plans = load("plans")
    plan = next(p for p in plans["plans"] if p["plan"] == policy["plan"])
    calculation = [
        eligible_amount(line, policy, plan) for line in lines if line.kind != "cash"
    ]
    cash = sum(line.amount for line in lines if line.kind == "cash")
    if cash:
        label = f"Cash, up to ${CASH_LIMIT:,.0f} in all"
        calculation.append(step(label, min(cash, CASH_LIMIT)))
    total = sum(entry["amount"] for entry in calculation)

    if paid_by_others:
        calculation.append(
            step("Less what others have paid or refunded", -paid_by_others)
        )
        total -= paid_by_others

    if benefit in plans["deductible_applies_to"] and total > 0:
        deductible = min(plan["deductible"], total)
        if deductible:
            calculation.append(step("Less the deductible", -deductible))
            total -= deductible

    maximum = plan[BENEFIT_MAXIMUM[benefit]]
    if benefit in ("trip_cancellation", "trip_interruption"):
        maximum = min(maximum, policy["trip"]["trip_cost"])
    if total > maximum:
        label = f"Less the amount over the maximum of ${maximum:,.0f}"
        calculation.append(step(label, maximum - total))
        total = maximum

    if total < 0:
        calculation.append(step("Nothing is left to pay", -total))
        total = 0.0

    payout = round(total, 2)
    return {
        "calculation": calculation,
        "payout": payout,
        "needs_sign_off": payout > approval_limit(),
    }
