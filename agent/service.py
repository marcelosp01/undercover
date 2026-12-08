"""The agent's web service: uv run -m agent.service.

The backend asks it to work the queue or a claim, and to pick a claim back up after
a sign-off. Each request is answered at once and the work goes on in a thread.
"""

import os
import threading
from collections.abc import Callable
from functools import partial
from urllib.parse import urlsplit

import truststore
import uvicorn
from fastapi import FastAPI, HTTPException

from agent.harness import carry_on, checkpointer, run_queue, work_claim

QUEUE = "queue"

app = FastAPI(title="UnderCover Agent")
jobs: list[threading.Thread] = []


def working() -> list[str]:
    """Return the names of the jobs still going."""
    jobs[:] = [job for job in jobs if job.is_alive()]
    return [job.name for job in jobs]


def start(name: str, task: Callable[[], None]) -> dict[str, str]:
    """Do a task in the background. Stopping the service stops it where it is."""
    job = threading.Thread(target=task, name=name, daemon=True)
    job.start()
    jobs.append(job)
    return {"status": "started"}


@app.get("/health")
def health() -> dict[str, bool]:
    """Say whether the agent is working."""
    return {"working": bool(working())}


@app.post("/runs/{run_id}", status_code=202)
def start_run(run_id: int) -> dict[str, str]:
    """Work the queue for a run."""
    if QUEUE in working():
        raise HTTPException(409, "A run is already going")
    return start(QUEUE, partial(run_queue, run_id))


@app.post("/claims/{claim_id}/run", status_code=202)
def run_claim(claim_id: str) -> dict[str, str]:
    """Work one waiting claim."""
    return start(claim_id, partial(work_claim, claim_id))


@app.post("/claims/{claim_id}/resume", status_code=202)
def resume_claim(claim_id: str) -> dict[str, str]:
    """Pick a claim back up after a sign-off."""
    return start(claim_id, partial(carry_on, claim_id))


def main() -> None:
    """Serve on the address in UNDERCOVER_AGENT."""
    truststore.inject_into_ssl()
    checkpointer()
    address = urlsplit(os.getenv("UNDERCOVER_AGENT", "http://127.0.0.1:8002"))
    uvicorn.run(app, host=address.hostname or "127.0.0.1", port=address.port or 8002)


if __name__ == "__main__":
    main()
