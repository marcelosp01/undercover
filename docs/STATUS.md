# Status

The pilot and the harness are built (`docs/PLAN_HARNESS.md`). Durable state is being built (`docs/PLAN_DURABLE.md`): phases 1 to 3 are done.

## What is built

- `backend/`: SQLAlchemy Core on Supabase (schema `undercover`, at most 4 connections) when `DATABASE_URL` is set, otherwise SQLite. Seeded from `data/` (never `data/evals/`). Claim state is derived from stored facts: `waiting`, `in_progress`, `awaiting_sign_off`, `decided`, `needs_handler`.
  - Rules in the backend: a payout over the limit in `data/company.json` ($1,000) cannot be paid until a handler signs off; one decision and one payment per claim; a claim can only be started when waiting.
  - A failed claim goes back to waiting; a second failure makes it `needs_handler`. A claim that already has a decision is never reset.
  - Runs, to-do lists and the agent's instructions (`backend/instructions/run.md`, `claim.md`). The wording and the manual are served by section.
  - Creating a run recovers claims left in progress; a server restart marks running runs failed and recovers open claims.
- `agent/`: the run agent (`runner.py`) works the queue through four tools: list the waiting claims, update the to-do list, work a claim and finish the run. `work_claim` enforces the cap, runs a fresh claim agent (`claim.py`) and returns one line. `finish_run` refuses while waiting claims remain inside the cap. The claim agent reads the wording and the manual by section, records a decision and pays when allowed. Every tool call is logged on the claim as a step. Retries, call limits and the stub model are in `harness.py` and `stub.py`.
- `backend/payout.py`: UnderCover's payout rules, which the claim agent reaches through its `calculate_payout` tool.
- Each claim's work is traced in Langfuse, in a session named after the claim and its thread, when the Langfuse keys are set. `start_claim` issues the thread id.
- `dashboard/`: the queue with state counts, the run panel with the to-do list and summary, each claim in full with its steps and the sections read, sign-off and payment, and the read-only instructions.
- `e2e/`: Playwright tests of the queue, a claim, the instructions, a capped run, sign-off and a single-claim run.

## API

`GET /api/claims`, `/api/claims/waiting`, `/api/claims/{id}`, `/api/policies/{id}`, `/api/plans/{plan}`, `/api/customers/{id}`, `/api/handlers`, `/api/policy-wording[/{n}]`, `/api/claims-manual[/{n}]`, `/api/instructions`, `/api/runs/latest`. Writes: `POST /api/claims/{id}/payout`, `/start`, `/steps`, `/decision`, `/fail`, `/sign-off`, `/payment`, `/run`; `POST /api/runs`, `POST /api/runs/{id}/start`, `PUT /api/runs/{id}/todos`, `POST /api/runs/{id}/finish`. See `/docs` on the running backend.

## How to run it

- `uv sync` and `npm install`, then `npm run dev` starts the backend and the dashboard. The database is created on first start. With `DATABASE_URL` in `.env` it is on Supabase.
- `npm run reseed` rebuilds our tables from `data/`, on the database in `.env`.
- From the dashboard: Run queue with a cap, or Run agent on one waiting claim.
- From the command line, with the backend running: `uv run -m agent.main --max-claims 5` works at most five claims; `uv run -m agent.main CLM-1001` works one; no argument works the whole queue.
- For a live run, reseed first and cap the run at five claims. `MODEL_NAME` overrides the default model.
- `npm run check` runs every check.

## Checked live

After reseeding, a run capped at five claims on the default model worked five claims (three approved, one declined, one referred), filled in and ticked off its to-do list, and left the other 20 waiting.
