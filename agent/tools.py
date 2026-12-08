"""The tools of both agents, each a thin call to the backend, and their contexts."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict

from langchain.tools import ToolRuntime
from langchain_core.tools import StructuredTool, ToolException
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
) -> str:
    """Record the decision, payout (zero unless approving), reasons and section."""
    body = {
        "decision": decision,
        "payout": payout,
        "explanation": explanation,
        "policy_section": policy_section,
    }
    claim = call("POST", f"/api/claims/{runtime.context.claim_id}/decision", body)
    return f"Recorded. The claim is now {claim['state'].replace('_', ' ')}."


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
    )
] + [api_tool(calculate_payout, parse_docstring=True)]


def describe(tool: str, args: dict[str, Any]) -> tuple[str, str] | None:
    """Say in a few words what a claim tool call does, as a (kind, text) pair."""
    texts = {
        "get_claim": ("action", "Read the claim"),
        "get_policy": ("action", f"Read the policy {args.get('policy_id')}"),
        "get_plan": ("action", f"Read the {args.get('plan')} plan"),
        "get_customer": ("action", "Read the customer's claim history"),
        "list_wording_sections": ("action", "Listed the policy wording sections"),
        "list_manual_sections": ("action", "Listed the claims manual sections"),
        "get_wording_section": (
            "read",
            f"Read policy wording section {args.get('section')}",
        ),
        "get_manual_section": (
            "read",
            f"Read claims manual section {args.get('section')}",
        ),
        "calculate_payout": ("action", "Worked out the payout"),
        "record_decision": (
            "action",
            f"Recorded the decision: {args.get('decision')}, "
            f"payout ${float(args.get('payout') or 0):,.2f}",
        ),
    }
    return texts.get(tool)


def add_step(claim_id: str, kind: str, text: str) -> None:
    """Log a step on a claim."""
    call("POST", f"/api/claims/{claim_id}/steps", {"kind": kind, "text": text})


def report(claim_id: str, failure: str = "") -> str:
    """Say in one line what happened to a claim."""
    claim = call("GET", f"/api/claims/{claim_id}")
    state = claim["state"].replace("_", " ")
    decision = claim["decision"]
    if decision:
        payout = f"payout ${decision['payout']:,.2f}"
        return f"{claim_id}: {decision['decision']}, {payout}, {state}."
    outcome = {
        "waiting": "back in the queue to be tried again",
        "needs_handler": "left for a handler",
    }.get(claim["state"], state)
    return f"{claim_id}: failed ({failure}). It is {outcome}."


@dataclass
class RunContext:
    """One run on the queue: its cap, how to work a claim and what has been done."""

    run_id: int
    cap: int
    work: Callable[[str], None]
    worked: set[str] = field(default_factory=set)
    finished: bool = False

    def missed(self) -> list[str]:
        """Return the waiting claims the run could still have worked within its cap."""
        if len(self.worked) >= self.cap:
            return []
        return [claim["claim_id"] for claim in call("GET", "/api/claims/waiting")]

    def finish(self, summary: str, status: str) -> None:
        """Save how the run ended."""
        body = {"summary": summary, "status": status, "missed": self.missed()}
        call("POST", f"/api/runs/{self.run_id}/finish", body)
        self.finished = True


class Todo(TypedDict):
    """One item on the to-do list."""

    text: str
    status: Literal["todo", "in_progress", "done", "left_for_handler"]


def list_waiting_claims() -> list[dict[str, Any]]:
    """List the claims waiting in the queue."""
    keep = ("claim_id", "claim_type", "amount_claimed", "summary")
    claims = call("GET", "/api/claims/waiting")
    return [{key: claim[key] for key in keep} for claim in claims]


def update_todos(runtime: ToolRuntime[RunContext], items: list[Todo]) -> str:
    """Replace the to-do list. Each item is a claim id and a status."""
    call("PUT", f"/api/runs/{runtime.context.run_id}/todos", {"items": items})
    return f"To-do list updated: {len(items)} items."


def work_claim(runtime: ToolRuntime[RunContext], claim_id: str) -> str:
    """Hand one waiting claim to a fresh helper and get back a one-line report."""
    run = runtime.context
    if claim_id not in run.worked and len(run.worked) >= run.cap:
        raise ToolException(f"Refused: the cap of {run.cap} claims is reached.")
    state = call("GET", f"/api/claims/{claim_id}")["state"]
    if state != "waiting":
        raise ToolException(f"Refused: {claim_id} is {state}, not waiting.")
    run.worked.add(claim_id)
    failure = ""
    try:
        run.work(claim_id)
    except Exception as error:
        failure = f"{type(error).__name__}: {error}"[:200]
    return report(claim_id, failure)


def finish_run(runtime: ToolRuntime[RunContext], summary: str) -> str:
    """Finish the run with a short summary for the handlers."""
    missed = runtime.context.missed()
    if missed:
        ids = ", ".join(missed)
        raise ToolException(f"Refused: these waiting claims are inside the cap: {ids}.")
    runtime.context.finish(summary, "complete")
    return "The run is finished."


RUN_TOOLS: list[StructuredTool] = [
    api_tool(function)
    for function in (list_waiting_claims, update_todos, work_claim, finish_run)
]
