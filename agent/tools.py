"""The claim agent's tools, each a thin call to one backend operation."""

from dataclasses import dataclass
from typing import Any, Literal

from langchain.tools import ToolRuntime
from langchain_core.tools import StructuredTool

from agent.api import api_tool, call


@dataclass
class ClaimContext:
    """What a claim agent works on: the claim is fixed, not chosen by the model."""

    claim_id: str


def get_claim(runtime: ToolRuntime[ClaimContext]) -> dict[str, Any]:
    """Get the claim: the story, the items claimed and every document."""
    claim = call("GET", f"/api/claims/{runtime.context.claim_id}")
    return {key: claim[key] for key in claim if key != "steps"}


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
]
