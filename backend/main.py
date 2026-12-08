"""The UnderCover backend."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import (
    Connection,
    RowMapping,
    Table,
    delete,
    func,
    insert,
    select,
    update,
)

from backend import documents
from backend.db import (
    approval_limit,
    claim_query,
    claim_state,
    claims,
    customers,
    engine,
    handlers,
    now,
    payments,
    plans,
    policies,
    ready,
    run_claims,
    runs,
    seed,
    steps,
    todos,
)
from backend.payout import Benefit, Line, Payout, work_out_payout

INSTRUCTIONS_DIR = Path(__file__).parent / "instructions"
MAX_ATTEMPTS = 2


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Create the database if it is missing.

    Open claims and runs are left as they are: the agent carries on with them.
    """
    if not ready():
        seed()
    yield


app = FastAPI(title="UnderCover", lifespan=lifespan)


class DecisionIn(BaseModel):
    """A decision on a claim."""

    decision: Literal["approve", "decline", "refer"]
    payout: float = Field(ge=0)
    explanation: str
    policy_section: str


class PayoutIn(BaseModel):
    """What the payout rules work from."""

    benefit: Benefit
    lines: list[Line]
    paid_by_others: float = Field(ge=0)


class StepIn(BaseModel):
    """One step the agent took on a claim."""

    kind: Literal["read", "action"]
    text: str


class FailIn(BaseModel):
    """Why an attempt on a claim failed."""

    reason: str


class SignOffIn(BaseModel):
    """The handler signing off a payout."""

    handler_id: str


class PayIn(BaseModel):
    """The amount to pay."""

    amount: float


class RunIn(BaseModel):
    """A new run of the agent on the queue."""

    cap: int = Field(ge=1)


class TodoIn(BaseModel):
    """One item on the agent's to-do list."""

    text: str
    status: Literal["todo", "in_progress", "done", "left_for_handler"]


class TodosIn(BaseModel):
    """The whole to-do list."""

    items: list[TodoIn]


class TakeIn(BaseModel):
    """A claim a run is about to work."""

    claim_id: str


class FinishIn(BaseModel):
    """How a run ended."""

    summary: str
    status: Literal["complete", "incomplete", "failed"]


def fetch(table: Table, value: str) -> dict[str, Any]:
    """Return one stored record, or raise a 404."""
    key = table.primary_key.columns.values()[0]
    with engine().connect() as db:
        data = db.scalar(select(table.c.data).where(key == value))
    if data is None:
        raise HTTPException(404, f"{value} not found")
    return json.loads(data)


def claim_row(db: Connection, claim_id: str) -> RowMapping:
    """Return a claim's row, or raise a 404."""
    query = claim_query().where(claims.c.claim_id == claim_id)
    row = db.execute(query).mappings().first()
    if row is None:
        raise HTTPException(404, f"{claim_id} not found")
    return row


def locked_claim(db: Connection, claim_id: str) -> RowMapping:
    """Return a claim's row, held until the transaction ends so writes queue up."""
    db.execute(
        select(claims.c.claim_id).where(claims.c.claim_id == claim_id).with_for_update()
    )
    return claim_row(db, claim_id)


def change_claim(db: Connection, claim_id: str, **values: object) -> None:
    """Update the facts stored on a claim."""
    db.execute(update(claims).where(claims.c.claim_id == claim_id).values(**values))


def add_step_row(db: Connection, claim_id: str, kind: str, text: str) -> None:
    """Store a step on a claim."""
    db.execute(insert(steps).values(claim_id=claim_id, kind=kind, text=text))


def fail(db: Connection, claim_id: str, reason: str) -> str:
    """Count a failed attempt and return the claim's new state."""
    row = locked_claim(db, claim_id)
    if row["decision"] is not None:
        return claim_state(row)
    attempts = row["attempts"] + 1
    needs_handler = attempts >= MAX_ATTEMPTS
    change_claim(
        db, claim_id, started=False, attempts=attempts, needs_handler=needs_handler
    )
    outcome = "left for a handler" if needs_handler else "back in the queue"
    add_step_row(
        db, claim_id, "action", f"Attempt {attempts} failed: {reason}. Claim {outcome}"
    )
    return "needs_handler" if needs_handler else "waiting"


def claim_summary(row: RowMapping, names: dict[str, str]) -> dict[str, Any]:
    """Return the queue fields of a claim."""
    data = json.loads(row["data"])
    return {
        "claim_id": data["claim_id"],
        "customer_id": data["customer_id"],
        "customer_name": names[data["customer_id"]],
        "claim_type": data["claim_type"],
        "summary": data["summary"],
        "amount_claimed": data["amount_claimed"],
        "state": claim_state(row),
        "attempts": row["attempts"],
    }


@app.get("/api/health", operation_id="health")
def health() -> dict[str, str]:
    """Check that the backend is running."""
    return {"status": "ok"}


def summaries(where: str = "") -> list[dict[str, Any]]:
    """Return the claim summaries, in order, for the claims that match where."""
    with engine().connect() as db:
        names = {
            row.customer_id: json.loads(row.data)["name"]
            for row in db.execute(select(customers))
        }
        query = claim_query().order_by(claims.c.claim_id)
        rows = db.execute(query).mappings().all()
    found = [claim_summary(row, names) for row in rows]
    return [claim for claim in found if not where or claim["state"] == where]


@app.get("/api/claims", operation_id="list_claims")
def list_claims() -> list[dict[str, Any]]:
    """List every claim with its state."""
    return summaries()


@app.get("/api/claims/waiting", operation_id="list_waiting_claims")
def list_waiting_claims() -> list[dict[str, Any]]:
    """List the claims waiting in the queue."""
    return summaries("waiting")


def full_claim(db: Connection, claim_id: str) -> dict[str, Any]:
    """Return one claim with its decision, sign-off, payment and steps."""
    row = claim_row(db, claim_id)
    query = (
        select(steps.c.id, steps.c.kind, steps.c.text, steps.c.at)
        .where(steps.c.claim_id == claim_id)
        .order_by(steps.c.id)
    )
    decision = payment = None
    if row["decision"] is not None:
        keys = ("decision", "payout", "explanation", "policy_section")
        decision = {key: row[key] for key in keys}
    if row["paid_amount"] is not None:
        payment = {
            "amount": row["paid_amount"],
            "signed_off_by": row["signed_off_by"],
            "signed_off_at": row["signed_off_at"],
            "paid_at": row["paid_at"],
        }
    return {
        **json.loads(row["data"]),
        "state": claim_state(row),
        "attempts": row["attempts"],
        "thread_id": row["thread_id"],
        "decision": decision,
        "signed_off_by": row["signed_off_by"],
        "signed_off_at": row["signed_off_at"],
        "payment": payment,
        "steps": [dict(step) for step in db.execute(query).mappings()],
    }


@app.get("/api/claims/in-progress", operation_id="list_in_progress_claims")
def list_in_progress_claims() -> list[dict[str, Any]]:
    """List the claims in progress, which a run carries on with first."""
    return summaries("in_progress")


@app.get("/api/claims/{claim_id}", operation_id="get_claim")
def get_claim(claim_id: str) -> dict[str, Any]:
    """Get one claim in full with its decision, steps and payment."""
    with engine().connect() as db:
        return full_claim(db, claim_id)


@app.get("/api/policies/{policy_id}", operation_id="get_policy")
def get_policy(policy_id: str) -> dict[str, Any]:
    """Get a policy."""
    return fetch(policies, policy_id)


@app.get("/api/plans/{plan}", operation_id="get_plan")
def get_plan(plan: str) -> dict[str, Any]:
    """Get a plan's limits."""
    return fetch(plans, plan)


@app.get("/api/customers/{customer_id}", operation_id="get_customer")
def get_customer(customer_id: str) -> dict[str, Any]:
    """Get a customer's name and claim history."""
    customer = fetch(customers, customer_id)
    keep = ("customer_id", "name", "customer_since", "previous_claims")
    return {key: customer[key] for key in keep}


@app.get("/api/handlers", operation_id="list_handlers")
def list_handlers() -> list[dict[str, Any]]:
    """List the claims handlers."""
    with engine().connect() as db:
        query = select(handlers.c.data).order_by(handlers.c.handler_id)
        return [json.loads(data) for data in db.scalars(query)]


def section_list(document: str) -> list[dict[str, Any]]:
    """List a document's section numbers and titles."""
    return [
        {"section": number, "title": title}
        for number, (title, _) in documents.sections(document).items()
    ]


def section_text(document: str, section: int) -> dict[str, Any]:
    """Return one section of a document, or raise a 404."""
    found = documents.sections(document).get(section)
    if found is None:
        raise HTTPException(404, f"Section {section} not found")
    return {"section": section, "title": found[0], "text": found[1]}


@app.get("/api/policy-wording", operation_id="list_wording_sections")
def list_wording_sections() -> list[dict[str, Any]]:
    """List the sections of the policy wording."""
    return section_list("wording")


@app.get("/api/policy-wording/{section}", operation_id="get_wording_section")
def get_wording_section(section: int) -> dict[str, Any]:
    """Get one section of the policy wording."""
    return section_text("wording", section)


@app.get("/api/claims-manual", operation_id="list_manual_sections")
def list_manual_sections() -> list[dict[str, Any]]:
    """List the sections of the claims manual."""
    return section_list("manual")


@app.get("/api/claims-manual/{section}", operation_id="get_manual_section")
def get_manual_section(section: int) -> dict[str, Any]:
    """Get one section of the claims manual."""
    return section_text("manual", section)


@app.get("/api/instructions", operation_id="get_instructions")
def get_instructions() -> dict[str, str]:
    """Get the agent's instructions for running the queue and for working a claim."""
    return {
        name: (INSTRUCTIONS_DIR / f"{name}.md").read_text(encoding="utf-8")
        for name in ("run", "claim")
    }


@app.post("/api/claims/{claim_id}/start", operation_id="start_claim")
def start_claim(claim_id: str) -> dict[str, str]:
    """Mark a waiting claim as in progress, on a new thread of work."""
    thread_id = f"{claim_id}-{uuid4().hex[:8]}"
    with engine().begin() as db:
        if claim_state(locked_claim(db, claim_id)) != "waiting":
            raise HTTPException(409, f"{claim_id} is not waiting")
        change_claim(db, claim_id, started=True, thread_id=thread_id)
        add_step_row(db, claim_id, "action", "Started the claim")
    return {"state": "in_progress", "thread_id": thread_id}


@app.post("/api/claims/{claim_id}/steps", operation_id="add_step")
def add_step(claim_id: str, step: StepIn) -> dict[str, str]:
    """Log a step on a claim."""
    with engine().begin() as db:
        claim_row(db, claim_id)
        add_step_row(db, claim_id, step.kind, step.text)
    return {"text": step.text}


@app.post("/api/claims/{claim_id}/payout", operation_id="calculate_payout")
def calculate_payout(claim_id: str, body: PayoutIn) -> Payout:
    """Work out the payout on a claim with UnderCover's payout rules."""
    with engine().connect() as db:
        claim = json.loads(claim_row(db, claim_id)["data"])
    policy = fetch(policies, claim["policy_id"])
    return work_out_payout(policy, body.benefit, body.lines, body.paid_by_others)


@app.post("/api/claims/{claim_id}/decision", operation_id="record_decision")
def record_decision(claim_id: str, body: DecisionIn) -> dict[str, Any]:
    """Record the decision on a claim, and accept a repeat of it as done."""
    if (body.decision == "approve") == (body.payout == 0):
        raise HTTPException(422, "An approval needs a payout and the others need none")
    with engine().begin() as db:
        row = locked_claim(db, claim_id)
        if row["decision"] is None:
            change_claim(db, claim_id, **body.model_dump())
        elif (row["decision"], row["payout"]) != (body.decision, body.payout):
            raise HTTPException(409, f"{claim_id} already has a decision")
        return full_claim(db, claim_id)


@app.post("/api/claims/{claim_id}/fail", operation_id="fail_claim")
def fail_claim(claim_id: str, body: FailIn) -> dict[str, str]:
    """Count a failed attempt: back to waiting, or left for a handler on the second."""
    with engine().begin() as db:
        return {"state": fail(db, claim_id, body.reason)}


@app.post("/api/claims/{claim_id}/sign-off", operation_id="sign_off_claim")
def sign_off_claim(claim_id: str, body: SignOffIn) -> dict[str, str]:
    """Let a handler sign off an approved payout over the limit."""
    with engine().begin() as db:
        row = locked_claim(db, claim_id)
        data = db.scalar(
            select(handlers.c.data).where(handlers.c.handler_id == body.handler_id)
        )
        if data is None or not json.loads(data)["can_approve_over_limit"]:
            raise HTTPException(409, f"{body.handler_id} cannot sign off")
        if claim_state(row) != "awaiting_sign_off":
            raise HTTPException(409, f"{claim_id} is not awaiting sign-off")
        change_claim(db, claim_id, signed_off_by=body.handler_id, signed_off_at=now())
        add_step_row(db, claim_id, "action", f"Signed off by {body.handler_id}")
    return {"state": "in_progress"}


@app.post("/api/claims/{claim_id}/payment", operation_id="pay_claim")
def pay_claim(claim_id: str, body: PayIn) -> dict[str, Any]:
    """Pay the approved payout once, after any sign-off it needs; accept a repeat."""
    with engine().begin() as db:
        row = locked_claim(db, claim_id)
        if row["decision"] != "approve":
            raise HTTPException(409, f"{claim_id} is not approved")
        if round(body.amount, 2) != round(row["payout"], 2):
            raise HTTPException(409, f"The approved payout is {row['payout']:.2f}")
        if row["paid_amount"] is None:
            if row["payout"] > approval_limit() and row["signed_off_by"] is None:
                raise HTTPException(409, "The payout needs a handler's sign-off first")
            db.execute(
                insert(payments).values(
                    claim_id=claim_id,
                    amount=body.amount,
                    signed_off_by=row["signed_off_by"],
                    signed_off_at=row["signed_off_at"],
                )
            )
            add_step_row(db, claim_id, "action", f"Paid ${body.amount:,.2f}")
        return full_claim(db, claim_id)


def run_record(db: Connection, run_id: int) -> dict[str, Any]:
    """Return a run with its to-do list, or raise a 404."""
    row = db.execute(select(runs).where(runs.c.id == run_id)).mappings().first()
    if row is None:
        raise HTTPException(404, f"Run {run_id} not found")
    items = (
        select(todos.c.text, todos.c.status)
        .where(todos.c.run_id == run_id)
        .order_by(todos.c.position)
    )
    taken = (
        select(run_claims.c.claim_id)
        .where(run_claims.c.run_id == run_id)
        .order_by(run_claims.c.claim_id)
    )
    return {
        **row,
        "claims": list(db.scalars(taken)),
        "missed": json.loads(row["missed"]),
        "todos": [dict(todo) for todo in db.execute(items).mappings()],
    }


@app.post("/api/runs", operation_id="create_run")
def create_run(body: RunIn) -> dict[str, Any]:
    """Create a run on the queue, or return the unfinished one to be finished."""
    with engine().begin() as db:
        unfinished = db.scalar(select(runs.c.id).where(runs.c.status == "running"))
        if unfinished is not None:
            return run_record(db, unfinished)
        created = db.execute(insert(runs).values(cap=body.cap))
        assert created.inserted_primary_key  # noqa: S101
        return run_record(db, created.inserted_primary_key[0])


@app.post("/api/runs/{run_id}/claims", operation_id="take_claim")
def take_claim(run_id: int, body: TakeIn) -> dict[str, Any]:
    """Count a claim against a run's cap, once."""
    with engine().begin() as db:
        db.execute(select(runs.c.id).where(runs.c.id == run_id).with_for_update())
        run = run_record(db, run_id)
        claim_row(db, body.claim_id)
        if body.claim_id not in run["claims"]:
            if len(run["claims"]) >= run["cap"]:
                raise HTTPException(409, f"The cap of {run['cap']} claims is reached")
            db.execute(insert(run_claims).values(run_id=run_id, claim_id=body.claim_id))
        return run_record(db, run_id)


@app.get("/api/runs/latest", operation_id="get_latest_run")
def get_latest_run() -> dict[str, Any] | None:
    """Get the current or most recent run with its to-do list, or null."""
    with engine().connect() as db:
        run_id = db.scalar(select(func.max(runs.c.id)))
        return None if run_id is None else run_record(db, run_id)


@app.get("/api/runs/{run_id}", operation_id="get_run")
def get_run(run_id: int) -> dict[str, Any]:
    """Get a run with its claims and to-do list."""
    with engine().connect() as db:
        return run_record(db, run_id)


def launch_queue(run_id: int) -> None:
    """Run the agent on the queue."""
    from agent.harness import run_queue  # noqa: PLC0415

    run_queue(run_id)


def launch_claim(claim_id: str) -> None:
    """Run the agent on one claim."""
    from agent.harness import work_claim  # noqa: PLC0415

    work_claim(claim_id)


@app.post("/api/runs/{run_id}/start", operation_id="start_run")
def start_run(run_id: int, background: BackgroundTasks) -> dict[str, str]:
    """Start the run agent on a created run in the background."""
    with engine().connect() as db:
        run_record(db, run_id)
    background.add_task(launch_queue, run_id)
    return {"status": "started"}


@app.put("/api/runs/{run_id}/todos", operation_id="set_todos")
def set_todos(run_id: int, body: TodosIn) -> dict[str, Any]:
    """Replace the run's to-do list."""
    with engine().begin() as db:
        run_record(db, run_id)
        db.execute(delete(todos).where(todos.c.run_id == run_id))
        if body.items:
            db.execute(
                insert(todos),
                [
                    {"run_id": run_id, "position": i, **item.model_dump()}
                    for i, item in enumerate(body.items)
                ],
            )
        return run_record(db, run_id)


@app.post("/api/runs/{run_id}/finish", operation_id="finish_run")
def finish_run(run_id: int, body: FinishIn) -> dict[str, Any]:
    """Finish a run, refusing to call it complete with claims missed inside the cap."""
    waiting = [claim["claim_id"] for claim in summaries("waiting")]
    with engine().begin() as db:
        run = run_record(db, run_id)
        missed = waiting if len(run["claims"]) < run["cap"] else []
        if body.status == "complete" and missed:
            ids = ", ".join(missed)
            raise HTTPException(409, f"These waiting claims are inside the cap: {ids}")
        values = {**body.model_dump(), "missed": json.dumps(missed)}
        db.execute(update(runs).where(runs.c.id == run_id).values(**values))
        return run_record(db, run_id)


@app.post("/api/claims/{claim_id}/run", operation_id="run_claim")
def run_claim(claim_id: str, background: BackgroundTasks) -> dict[str, str]:
    """Run the claim agent on one named claim in the background."""
    with engine().connect() as db:
        if claim_state(claim_row(db, claim_id)) != "waiting":
            raise HTTPException(409, f"{claim_id} is not waiting")
    background.add_task(launch_claim, claim_id)
    return {"status": "started"}
