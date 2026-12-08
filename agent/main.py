"""The UnderCover Agent: uv run -m agent.main [CLAIM_ID] [--max-claims N]."""

import argparse

import truststore
from dotenv import load_dotenv

from agent.api import call
from agent.claim import run
from agent.runner import run_queue

__all__ = ["main", "run", "run_queue"]


def main(argv: list[str] | None = None) -> None:
    """Work one named claim, or the queue up to a cap on the number of claims."""
    parser = argparse.ArgumentParser(description="Run the UnderCover Agent.")
    parser.add_argument("claim_id", nargs="?", help="work this one claim only")
    parser.add_argument(
        "--max-claims", type=int, help="work at most this many claims (default: all)"
    )
    args = parser.parse_args(argv)
    if args.claim_id:
        print(run(args.claim_id))
        return
    cap = args.max_claims or len(call("GET", "/api/claims"))
    created = call("POST", "/api/runs", {"cap": cap})
    run_queue(created["id"], cap)
    finished = call("GET", "/api/runs/latest")
    print(f"Run {finished['id']} {finished['status']}: {finished['summary']}")


if __name__ == "__main__":
    truststore.inject_into_ssl()
    load_dotenv(override=True)
    main()
