"""The database: tables, seed data and claim state, on SQLite or Postgres."""

import json
import os
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any

from sqlalchemy import (
    Boolean,
    Column,
    Connection,
    Engine,
    Float,
    Integer,
    MetaData,
    NullPool,
    RowMapping,
    Select,
    String,
    Table,
    Text,
    create_engine,
    insert,
    inspect,
    make_url,
    select,
    text,
)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SCHEMA = "undercover"
POOL_SIZE = 4
# Keep idle connections alive instead of testing one before each use, which would
# cost a round trip to the database on every request.
KEEPALIVE = {"keepalives": 1, "keepalives_idle": 30, "keepalives_interval": 10}

metadata = MetaData()


def now() -> str:
    """Return the time in UTC, as stored and sent to the dashboard."""
    return datetime.now(UTC).isoformat(timespec="seconds")


def records(name: str, key: str) -> Table:
    """Declare a table of seed records held as JSON."""
    return Table(
        name,
        metadata,
        Column(key, String, primary_key=True),
        Column("data", Text, nullable=False),
    )


claims = Table(
    "claims",
    metadata,
    Column("claim_id", String, primary_key=True),
    Column("data", Text, nullable=False),
    Column("started", Boolean, nullable=False, default=False),
    Column("attempts", Integer, nullable=False, default=0),
    Column("needs_handler", Boolean, nullable=False, default=False),
    Column("thread_id", String),
    Column("decision", String),
    Column("payout", Float),
    Column("explanation", Text),
    Column("policy_section", Text),
    Column("signed_off_by", String),
    Column("signed_off_at", String),
)
policies = records("policies", "policy_id")
customers = records("customers", "customer_id")
handlers = records("handlers", "handler_id")
plans = records("plans", "plan")
steps = Table(
    "steps",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("claim_id", String, nullable=False),
    Column("kind", String, nullable=False),
    Column("text", Text, nullable=False),
    Column("at", String, nullable=False, default=now),
)
runs = Table(
    "runs",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("cap", Integer, nullable=False),
    Column("status", String, nullable=False, default="running"),
    Column("summary", Text, nullable=False, default=""),
    Column("missed", Text, nullable=False, default="[]"),
    Column("started_at", String, nullable=False, default=now),
)
run_claims = Table(
    "run_claims",
    metadata,
    Column("run_id", Integer, primary_key=True),
    Column("claim_id", String, primary_key=True),
)
todos = Table(
    "todos",
    metadata,
    Column("run_id", Integer, nullable=False),
    Column("position", Integer, nullable=False),
    Column("text", Text, nullable=False),
    Column("status", String, nullable=False),
)
payments = Table(
    "payments",
    metadata,
    Column("claim_id", String, primary_key=True),
    Column("amount", Float, nullable=False),
    Column("signed_off_by", String),
    Column("signed_off_at", String),
    Column("paid_at", String, nullable=False, default=now),
)


def db_path() -> Path:
    """Return the SQLite file, from UNDERCOVER_DB or the default."""
    return Path(os.getenv("UNDERCOVER_DB") or Path(__file__).parent / "undercover.db")


@cache
def engine_for(url: str) -> Engine:
    """Return the engine for one database, with a small pool on Postgres."""
    if url.startswith("sqlite"):
        return create_engine(url, poolclass=NullPool, connect_args={"timeout": 30})
    return create_engine(
        make_url(url).set(drivername="postgresql+psycopg"),
        pool_size=POOL_SIZE,
        max_overflow=0,
        pool_recycle=1800,
        connect_args={"options": f"-c search_path={SCHEMA}", **KEEPALIVE},
    )


def engine() -> Engine:
    """Return the engine: Postgres when DATABASE_URL is set, otherwise SQLite."""
    return engine_for(os.getenv("DATABASE_URL") or f"sqlite:///{db_path()}")


def autocommit() -> Connection:
    """Connect without a transaction, for reads and single writes.

    A transaction costs two extra round trips to the database.
    """
    return engine().connect().execution_options(isolation_level="AUTOCOMMIT")


def load(name: str) -> Any:  # noqa: ANN401
    """Read one JSON file from data/."""
    return json.loads((DATA_DIR / f"{name}.json").read_text(encoding="utf-8"))


def seed() -> None:
    """Rebuild our tables from data/, leaving any other tables alone."""
    seeds = {
        claims: load("claims"),
        policies: load("policies"),
        customers: load("customers"),
        handlers: load("handlers"),
        plans: load("plans")["plans"],
    }
    with engine().begin() as db:
        if db.dialect.name == "postgresql":
            db.execute(text(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}"))
        metadata.drop_all(db)
        metadata.create_all(db)
        for table, rows in seeds.items():
            key = table.primary_key.columns.keys()[0]
            db.execute(
                insert(table),
                [{key: row[key], "data": json.dumps(row)} for row in rows],
            )


def ready() -> bool:
    """Say whether the database holds the claims table."""
    return inspect(engine()).has_table(claims.name)


def approval_limit() -> float:
    """Return the payout above which a handler must sign off."""
    return float(load("company")["payout_approval_limit"])


def claim_query() -> Select[Any]:
    """Select claims with what has been paid on them."""
    return select(
        claims, payments.c.amount.label("paid_amount"), payments.c.paid_at
    ).outerjoin(payments, payments.c.claim_id == claims.c.claim_id)


def claim_state(row: RowMapping) -> str:
    """Work out a claim's state from the facts stored on it."""
    if row["decision"] is None:
        if row["needs_handler"]:
            return "needs_handler"
        return "in_progress" if row["started"] else "waiting"
    if row["decision"] != "approve" or row["paid_amount"] is not None:
        return "decided"
    if row["payout"] > approval_limit() and row["signed_off_by"] is None:
        return "awaiting_sign_off"
    return "in_progress"
