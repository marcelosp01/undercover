"""The SQLite database: schema, seed data and claim state."""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SEED_FILES = ("claims", "policies", "customers", "handlers")

SCHEMA = """
CREATE TABLE claims (
    claim_id TEXT PRIMARY KEY, data TEXT NOT NULL,
    started INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
    needs_handler INTEGER NOT NULL DEFAULT 0, thread_id TEXT,
    decision TEXT, payout REAL, explanation TEXT, policy_section TEXT,
    signed_off_by TEXT, paid_amount REAL);
CREATE TABLE policies (policy_id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE customers (customer_id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE handlers (handler_id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE plans (plan TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT, claim_id TEXT NOT NULL,
    kind TEXT NOT NULL, text TEXT NOT NULL,
    at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, cap INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'running', summary TEXT NOT NULL DEFAULT '',
    missed TEXT NOT NULL DEFAULT '[]',
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE todos (
    run_id INTEGER NOT NULL, position INTEGER NOT NULL,
    text TEXT NOT NULL, status TEXT NOT NULL);
"""

CLAIM_COLUMNS = (
    "claim_id, data, started, attempts, needs_handler, decision, payout, "
    "explanation, policy_section, signed_off_by, paid_amount, thread_id"
)


def db_path() -> Path:
    """Return the database file, from UNDERCOVER_DB or the default."""
    return Path(os.getenv("UNDERCOVER_DB") or Path(__file__).parent / "undercover.db")


def connect() -> sqlite3.Connection:
    """Open a connection that returns rows as mappings."""
    connection = sqlite3.connect(db_path(), timeout=30)
    connection.row_factory = sqlite3.Row
    return connection


def load(name: str) -> Any:  # noqa: ANN401
    """Read one JSON file from data/."""
    return json.loads((DATA_DIR / f"{name}.json").read_text(encoding="utf-8"))


def seed() -> None:
    """Replace the database with a fresh one built from data/."""
    db_path().unlink(missing_ok=True)
    keys = {
        "claims": "claim_id",
        "policies": "policy_id",
        "customers": "customer_id",
        "handlers": "handler_id",
    }
    with closing(connect()) as connection, connection:
        connection.executescript(SCHEMA)
        for name in SEED_FILES:
            for row in load(name):
                connection.execute(
                    f"INSERT INTO {name} ({keys[name]}, data) VALUES (?, ?)",  # noqa: S608
                    (row[keys[name]], json.dumps(row)),
                )
        for plan in load("plans")["plans"]:
            connection.execute(
                "INSERT INTO plans VALUES (?, ?)", (plan["plan"], json.dumps(plan))
            )


def ready() -> bool:
    """Say whether the database file exists and holds the claims table."""
    if not db_path().exists():
        return False
    with closing(connect()) as connection:
        found = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'claims'"
        ).fetchone()
    return found is not None


def approval_limit() -> float:
    """Return the payout above which a handler must sign off."""
    return float(load("company")["payout_approval_limit"])


def claim_state(row: sqlite3.Row) -> str:
    """Work out a claim's state from the facts stored on it."""
    if row["decision"] is None:
        if row["needs_handler"]:
            return "needs_handler"
        return "in_progress" if row["started"] else "waiting"
    over_limit = row["decision"] == "approve" and row["payout"] > approval_limit()
    if over_limit and row["signed_off_by"] is None:
        return "awaiting_sign_off"
    return "decided"
