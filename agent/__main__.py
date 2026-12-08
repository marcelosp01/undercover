"""The UnderCover Agent: uv run -m agent [CLAIM_ID] [--max-claims N]."""

import argparse

import truststore
from dotenv import load_dotenv

from agent.api import call
from agent.harness import run_one, run_queue


def main(argv: list[str] | None = None) -> None:
    """Work one named claim, or the queue up to a cap on the number of claims."""
    parser = argparse.ArgumentParser(description="Run the UnderCover Agent.")
    parser.add_argument("claim_id", nargs="?", help="work this one claim only")
    parser.add_argument(
        "--max-claims", type=int, help="work at most this many claims (default: all)"
    )
    args = parser.parse_args(argv)
    if call("GET", "/api/agent")["working"]:
        parser.exit(
            1, "The agent service is working. Try again when it has finished.\n"
        )
    if args.claim_id:
        print(run_one(args.claim_id))
        return
    latest = call("GET", "/api/runs/latest")
    cap = args.max_claims or len(call("GET", "/api/claims"))
    run = call("POST", "/api/runs", {"cap": cap})
    if latest and latest["id"] == run["id"]:
        print(
            f"Finishing run {run['id']}, stopped earlier, with its cap of {run['cap']}."
        )
    run_queue(run["id"])
    finished = call("GET", "/api/runs/latest")
    print(f"Run {finished['id']} {finished['status']}: {finished['summary']}")


if __name__ == "__main__":
    truststore.inject_into_ssl()
    load_dotenv(override=True)
    main()
