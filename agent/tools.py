"""The claim agent's tools, each a thin call to one backend operation."""

from dataclasses import dataclass
from typing import Any, Literal

from langchain.tools import ToolRuntime
from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from agent.api import api_tool, call


@dataclass
class ClaimContext:
    """What a claim agent works on: the claim is fixed, not chosen by the model."""

    claim_id: str


def get_claim(runtime: ToolRuntime[ClaimContext]) -> dict[str, Any]:
    """Get the claim: the story, the items claimed and every document."""
    claim = call("GET", f"/api/claims/{runtime.context.claim_id}")
    return {key: claim[key] for key in claim if key not in ("steps", "thread_id")}


def get_policy(policy_id: str) -> dict[str, Any]:
    """Get a policy: plan, add-ons, purchase date, trip and travelers."""
    return call("GET", f"/api/policies/{policy_id}")


def get_plan(plan: str) -> dict[str, Any]:
    """Get a plan's limits, waiting periods and deductible."""
    return call("GET", f"/api/plans/{plan}")


def get_customer(customer_id: str) -> dict[str, Any]:
    """Get a customer's name and claim history."""
    return call("GET", f"/api/customers/{customer_id}")


def list_wording_sections() -> list[dict[str, Any]]:
    """List the numbers and titles of the policy wording's sections."""
    return call("GET", "/api/policy-wording")


def get_wording_section(section: int) -> dict[str, Any]:
    """Read one section of the policy wording."""
    return call("GET", f"/api/policy-wording/{section}")


def list_manual_sections() -> list[dict[str, Any]]:
    """List the numbers and titles of the claims manual's sections."""
    return call("GET", "/api/claims-manual")


def get_manual_section(section: int) -> dict[str, Any]:
    """Read one section of the claims manual."""
    return call("GET", f"/api/claims-manual/{section}")


class Line(BaseModel):
    """One covered item or expense on a claim."""

    description: str = Field(description="What the item or expense is")
    amount: float = Field(
        description="The total claimed for the line in US dollars, before any limits. "
        "For several items, the total for all of them"
    )
    quantity: int = Field(
        description="How many separate items the line holds, such as 3 for three "
        "shirts. A pair or a set is one item. 1 for an expense"
    )
    kind: Literal[
        "item", "electronics", "cash", "expense", "hotel", "meals_without_receipts"
    ] = Field(
        description="item: a belonging, or a pair or set that counts as one item. "
        "electronics: only a phone, tablet, laptop, camera or its lens, e-reader or "
        "smartwatch; any other device is an item. cash: cash that was lost or stolen. "
        "expense: any other cost with a receipt, such as a medical bill, a meal, a "
        "taxi, a fee or a prepaid trip cost. hotel: a hotel during a trip delay. "
        "meals_without_receipts: meals during a trip delay with no receipts."
    )
    nights: int = Field(description="For a hotel, the number of nights, otherwise 0")
    hours: float = Field(
        description="For meals without receipts, the length of the delay in hours, "
        "otherwise 0"
    )


def calculate_payout(
    runtime: ToolRuntime[ClaimContext],
    benefit: Literal[
        "trip_cancellation",
        "trip_interruption",
        "trip_delay",
        "baggage_delay",
        "baggage",
        "passport",
        "emergency_medical",
    ],
    lines: list[Line],
    paid_by_others: float,
) -> dict[str, Any]:
    """Work out the payout on an approved claim with UnderCover's payout rules.

    Args:
        benefit: The benefit the claim is paid under
        lines: The covered items and expenses, one for each line of the claim, with
            any excluded ones left out. A pair or a set counts as one item
        paid_by_others: Anything a carrier, hotel or other party has paid or refunded
            for the same loss, otherwise 0
    """
    body = {
        "benefit": benefit,
        "lines": [line.model_dump() for line in lines],
        "paid_by_others": paid_by_others,
    }
    return call("POST", f"/api/claims/{runtime.context.claim_id}/payout", body)


def record_decision(
    runtime: ToolRuntime[ClaimContext],
    decision: Literal["approve", "decline", "refer"],
    payout: float,
    explanation: str,
    policy_section: str,
) -> dict[str, Any]:
    """Record the decision, payout (zero unless approving), reasons and section."""
    body = {
        "decision": decision,
        "payout": payout,
        "explanation": explanation,
        "policy_section": policy_section,
    }
    return call("POST", f"/api/claims/{runtime.context.claim_id}/decision", body)


def pay_claim(runtime: ToolRuntime[ClaimContext], amount: float) -> dict[str, Any]:
    """Pay the approved payout. Refused over $1,000 until a handler signs off."""
    claim_id = runtime.context.claim_id
    return call("POST", f"/api/claims/{claim_id}/payment", {"amount": amount})


CLAIM_TOOLS: list[StructuredTool] = [
    api_tool(function)
    for function in (
        get_claim,
        get_policy,
        get_plan,
        get_customer,
        list_wording_sections,
        get_wording_section,
        list_manual_sections,
        get_manual_section,
        record_decision,
        pay_claim,
    )
] + [api_tool(calculate_payout, parse_docstring=True)]
