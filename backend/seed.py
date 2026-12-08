"""Rebuild the database from data/: uv run -m backend.seed."""

from backend.db import engine, seed

if __name__ == "__main__":
    seed()
    print(f"Seeded {engine().url}")
