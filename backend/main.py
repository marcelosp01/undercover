"""The UnderCover backend."""

import json
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, closing
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel, Field

from backend import documents
from backend.db import (
    CLAIM_COLUMNS,
    approval_limit,
    claim_state,
    connect,
    ready,
    seed,
)
from backend.payout import Benefit, Line, Payout, work_out_payout

INSTRUCTIONS_DIR = Path(__file__).parent / "instructions"
MAX_ATTEMPTS = 2


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Create the database if it is missing and clean up after a restart."""
    if not ready():
        seed()
    with closing(connect()) as connection, connection:
        connection.execute("UPDATE runs SET status = 'failed' WHERE status = 'running'")
        for claim_id in in_progress_ids(connection):
            fail(connection, claim_id, "The server restarted while the claim was open")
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


class FinishIn(BaseModel):
    """How a run ended."""

    summary: str
    status: Literal["complete", "incomplete", "failed"]
    missed: list[str]


def fetch(table: str, key: str, value: str) -> dict[str, Any]:
    """Return one stored record, or raise a 404."""
    with closing(connect()) as connection:
        row = connection.execute(
            f"SELECT data FROM {table} WHERE {key} = ?",  # noqa: S608
            (value,),
        ).fetchone()
    if row is None:
        raise HTTPException(404, f"{value} not found")
    return json.loads(row["data"])


def claim_row(connection: sqlite3.Connection, claim_id: str) -> sqlite3.Row:
    """Return a claim's row, or raise a 404."""
    row = connection.execute(
        f"SELECT {CLAIM_COLUMNS} FROM claims WHERE claim_id = ?",  # noqa: S608
        (claim_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"{claim_id} not found")
    return row


def in_progress_ids(connection: sqlite3.Connection) -> list[str]:
    """Return the ids of claims the agent has started and not finished."""
    rows = connection.execute(
        "SELECT claim_id FROM claims WHERE started = 1 AND decision IS NULL"
    ).fetchall()
    return [row["claim_id"] for row in rows]


def add_step_row(
    connection: sqlite3.Connection, claim_id: str, kind: str, text: str
) -> None:
    """Store a step on a claim."""
    connection.execute(
        "INSERT INTO steps (claim_id, kind, text) VALUES (?, ?, ?)",
        (claim_id, kind, text),
    )


def fail(connection: sqlite3.Connection, claim_id: str, reason: str) -> str:
    """Count a failed attempt and return the claim's new state."""
    row = claim_row(connection, claim_id)
    if row["decision"] is not None:
        return claim_state(row)
    attempts = row["attempts"] + 1
    needs_handler = attempts >= MAX_ATTEMPTS
    connection.execute(
        "UPDATE claims SET started = 0, attempts = ?, needs_handler = ? "
        "WHERE claim_id = ?",
        (attempts, int(needs_handler), claim_id),
    )
    outcome = "left for a handler" if needs_handler else "back in the queue"
    add_step_row(
        connection,
        claim_id,
        "action",
        f"Attempt {attempts} failed: {reason}. Claim {outcome}",
    )
    return "needs_handler" if needs_handler else "waiting"


def claim_summary(row: sqlite3.Row, names: dict[str, str]) -> dict[str, Any]:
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
    with closing(connect()) as connection:
        names = {
            row["customer_id"]: json.loads(row["data"])["name"]
            for row in connection.execute("SELECT * FROM customers")
        }
        rows = connection.execute(
            f"SELECT {CLAIM_COLUMNS} FROM claims ORDER BY claim_id"  # noqa: S608
        ).fetchall()
    claims = [claim_summary(row, names) for row in rows]
    return [claim for claim in claims if not where or claim["state"] == where]


@app.get("/api/claims", operation_id="list_claims")
def list_claims() -> list[dict[str, Any]]:
    """List every claim with its state."""
    return summaries()


@app.get("/api/claims/waiting", operation_id="list_waiting_claims")
def list_waiting_claims() -> list[dict[str, Any]]:
    """List the claims waiting in the queue."""
    return summaries("waiting")


@app.get("/api/claims/{claim_id}", operation_id="get_claim")
def get_claim(claim_id: str) -> dict[str, Any]:
    """Get one claim in full with its decision, steps and payment."""
    with closing(connect()) as connection:
        row = claim_row(connection, claim_id)
        steps = connection.execute(
            "SELECT id, kind, text, at FROM steps WHERE claim_id = ? ORDER BY id",
            (claim_id,),
        ).fetchall()
    decision = None
    if row["decision"] is not None:
        decision = {
            "decision": row["decision"],
            "payout": row["payout"],
            "explanation": row["explanation"],
            "policy_section": row["policy_section"],
        }
    return {
        **json.loads(row["data"]),
        "state": claim_state(row),
        "attempts": row["attempts"],
        "thread_id": row["thread_id"],
        "decision": decision,
        "signed_off_by": row["signed_off_by"],
        "paid_amount": row["paid_amount"],
        "steps": [dict(step) for step in steps],
    }


@app.get("/api/policies/{policy_id}", operation_id="get_policy")
def get_policy(policy_id: str) -> dict[str, Any]:
    """Get a policy."""
    return fetch("policies", "policy_id", policy_id)


@app.get("/api/plans/{plan}", operation_id="get_plan")
def get_plan(plan: str) -> dict[str, Any]:
    """Get a plan's limits."""
    return fetch("plans", "plan", plan)


@app.get("/api/customers/{customer_id}", operation_id="get_customer")
def get_customer(customer_id: str) -> dict[str, Any]:
    """Get a customer's name and claim history."""
    customer = fetch("customers", "customer_id", customer_id)
    keep = ("customer_id", "name", "customer_since", "previous_claims")
    return {key: customer[key] for key in keep}


@app.get("/api/handlers", operation_id="list_handlers")
def list_handlers() -> list[dict[str, Any]]:
    """List the claims handlers."""
    with closing(connect()) as connection:
        rows = connection.execute("SELECT data FROM handlers ORDER BY handler_id")
        return [json.loads(row["data"]) for row in rows]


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
    with closing(connect()) as connection, connection:
        claim_row(connection, claim_id)
        started = connection.execute(
            "UPDATE claims SET started = 1, thread_id = ? WHERE claim_id = ? "
            "AND started = 0 AND decision IS NULL AND needs_handler = 0",
            (thread_id, claim_id),
        )
        if started.rowcount == 0:
            raise HTTPException(409, f"{claim_id} is not waiting")
        add_step_row(connection, claim_id, "action", "Started the claim")
    return {"state": "in_progress", "thread_id": thread_id}


@app.post("/api/claims/{claim_id}/steps", operation_id="add_step")
def add_step(claim_id: str, step: StepIn) -> dict[str, str]:
    """Log a step on a claim."""
    with closing(connect()) as connection, connection:
        claim_row(connection, claim_id)
        add_step_row(connection, claim_id, step.kind, step.text)
    return {"text": step.text}


@app.post("/api/claims/{claim_id}/payout", operation_id="calculate_payout")
def calculate_payout(claim_id: str, body: PayoutIn) -> Payout:
    """Work out the payout on a claim with UnderCover's payout rules."""
    with closing(connect()) as connection:
        claim = json.loads(claim_row(connection, claim_id)["data"])
    policy = fetch("policies", "policy_id", claim["policy_id"])
    return work_out_payout(policy, body.benefit, body.lines, body.paid_by_others)


@app.post("/api/claims/{claim_id}/decision", operation_id="record_decision")
def record_decision(claim_id: str, body: DecisionIn) -> dict[str, str]:
    """Record the decision on a claim that has none yet."""
    if (body.decision == "approve") == (body.payout == 0):
        raise HTTPException(422, "An approval needs a payout and the others need none")
    with closing(connect()) as connection, connection:
        claim_row(connection, claim_id)
        saved = connection.execute(
            "UPDATE claims SET decision = ?, payout = ?, explanation = ?, "
            "policy_section = ? WHERE claim_id = ? AND decision IS NULL",
            (
                body.decision,
                body.payout,
                body.explanation,
                body.policy_section,
                claim_id,
            ),
        )
        if saved.rowcount == 0:
            raise HTTPException(409, f"{claim_id} already has a decision")
        state = claim_state(claim_row(connection, claim_id))
    return {"state": state}


@app.post("/api/claims/{claim_id}/fail", operation_id="fail_claim")
def fail_claim(claim_id: str, body: FailIn) -> dict[str, str]:
    """Count a failed attempt: back to waiting, or left for a handler on the second."""
    with closing(connect()) as connection, connection:
        return {"state": fail(connection, claim_id, body.reason)}


@app.post("/api/claims/{claim_id}/sign-off", operation_id="sign_off_claim")
def sign_off_claim(claim_id: str, body: SignOffIn) -> dict[str, str]:
    """Let a handler sign off an approved payout over the limit."""
    with closing(connect()) as connection, connection:
        row = claim_row(connection, claim_id)
        handler = connection.execute(
            "SELECT data FROM handlers WHERE handler_id = ?", (body.handler_id,)
        ).fetchone()
        if handler is None or not json.loads(handler["data"])["can_approve_over_limit"]:
            raise HTTPException(409, f"{body.handler_id} cannot sign off")
        if claim_state(row) != "awaiting_sign_off":
            raise HTTPException(409, f"{claim_id} is not awaiting sign-off")
        connection.execute(
            "UPDATE claims SET signed_off_by = ? WHERE claim_id = ?",
            (body.handler_id, claim_id),
        )
        add_step_row(connection, claim_id, "action", f"Signed off by {body.handler_id}")
    return {"state": "decided"}


@app.post("/api/claims/{claim_id}/payment", operation_id="pay_claim")
def pay_claim(claim_id: str, body: PayIn) -> dict[str, float]:
    """Pay the approved payout, once, and only after sign-off when over the limit."""
    with closing(connect()) as connection, connection:
        row = claim_row(connection, claim_id)
        if row["decision"] != "approve":
            raise HTTPException(409, f"{claim_id} is not approved")
        if round(body.amount, 2) != round(row["payout"], 2):
            raise HTTPException(409, f"The approved payout is {row['payout']:.2f}")
        if row["payout"] > approval_limit() and row["signed_off_by"] is None:
            raise HTTPException(409, "The payout needs a handler's sign-off first")
        paid = connection.execute(
            "UPDATE claims SET paid_amount = ? WHERE claim_id = ? "
            "AND paid_amount IS NULL",
            (body.amount, claim_id),
        )
        if paid.rowcount == 0:
            raise HTTPException(409, f"{claim_id} is already paid")
        add_step_row(connection, claim_id, "action", f"Paid ${body.amount:,.2f}")
    return {"paid": body.amount}


def run_record(connection: sqlite3.Connection, run_id: int) -> dict[str, Any]:
    """Return a run with its to-do list, or raise a 404."""
    row = connection.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"Run {run_id} not found")
    todos = connection.execute(
        "SELECT text, status FROM todos WHERE run_id = ? ORDER BY position", (run_id,)
    ).fetchall()
    return {
        "id": row["id"],
        "cap": row["cap"],
        "status": row["status"],
        "summary": row["summary"],
        "missed": json.loads(row["missed"]),
        "started_at": row["started_at"],
        "todos": [dict(todo) for todo in todos],
    }


@app.post("/api/runs", operation_id="create_run")
def create_run(body: RunIn) -> dict[str, Any]:
    """Create a run of the agent on the queue, recovering claims left open."""
    with closing(connect()) as connection, connection:
        if connection.execute("SELECT 1 FROM runs WHERE status = 'running'").fetchone():
            raise HTTPException(409, "A run is already going")
        for claim_id in in_progress_ids(connection):
            fail(connection, claim_id, "An earlier run left the claim open")
        run_id = connection.execute(
            "INSERT INTO runs (cap) VALUES (?)", (body.cap,)
        ).lastrowid
        return run_record(connection, run_id or 0)


@app.get("/api/runs/latest", operation_id="get_latest_run")
def get_latest_run() -> dict[str, Any] | None:
    """Get the current or most recent run with its to-do list, or null."""
    with closing(connect()) as connection:
        row = connection.execute("SELECT MAX(id) AS id FROM runs").fetchone()
        if row["id"] is None:
            return None
        return run_record(connection, row["id"])


def launch_queue(run_id: int, cap: int) -> None:
    """Run the agent on the queue."""
    from agent.main import run_queue  # noqa: PLC0415

    run_queue(run_id, cap)


def launch_claim(claim_id: str) -> None:
    """Run the agent on one claim."""
    from agent.main import run  # noqa: PLC0415

    run(claim_id)


@app.post("/api/runs/{run_id}/start", operation_id="start_run")
def start_run(run_id: int, background: BackgroundTasks) -> dict[str, str]:
    """Start the run agent on a created run in the background."""
    with closing(connect()) as connection:
        cap = run_record(connection, run_id)["cap"]
    background.add_task(launch_queue, run_id, cap)
    return {"status": "started"}


@app.put("/api/runs/{run_id}/todos", operation_id="set_todos")
def set_todos(run_id: int, body: TodosIn) -> dict[str, Any]:
    """Replace the run's to-do list."""
    with closing(connect()) as connection, connection:
        run_record(connection, run_id)
        connection.execute("DELETE FROM todos WHERE run_id = ?", (run_id,))
        connection.executemany(
            "INSERT INTO todos VALUES (?, ?, ?, ?)",
            [(run_id, i, item.text, item.status) for i, item in enumerate(body.items)],
        )
        return run_record(connection, run_id)


@app.post("/api/runs/{run_id}/finish", operation_id="finish_run")
def finish_run(run_id: int, body: FinishIn) -> dict[str, Any]:
    """Save a run's summary and mark how it ended."""
    with closing(connect()) as connection, connection:
        run_record(connection, run_id)
        connection.execute(
            "UPDATE runs SET status = ?, summary = ?, missed = ? WHERE id = ?",
            (body.status, body.summary, json.dumps(body.missed), run_id),
        )
        return run_record(connection, run_id)


@app.post("/api/claims/{claim_id}/run", operation_id="run_claim")
def run_claim(claim_id: str, background: BackgroundTasks) -> dict[str, str]:
    """Run the claim agent on one named claim in the background."""
    with closing(connect()) as connection:
        if claim_state(claim_row(connection, claim_id)) != "waiting":
            raise HTTPException(409, f"{claim_id} is not waiting")
    background.add_task(launch_claim, claim_id)
    return {"status": "started"}
