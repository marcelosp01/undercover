# Status

The pilot, the harness (`docs/PLAN_HARNESS.md`) and durable state (`docs/PLAN_DURABLE.md`) are built.

## What is built

- `backend/`: SQLAlchemy Core on Supabase (schema `undercover`, at most 4 connections) when `DATABASE_URL` is set, otherwise SQLite. Seeded from `data/` (never `data/evals/`). Claim state is derived from stored facts: `waiting`, `in_progress`, `awaiting_sign_off`, `decided`, `needs_handler`.
  - Rules in the backend: a payout over the limit in `data/company.json` ($1,000) cannot be paid until a handler signs off; one decision and one payment per claim; a claim can only be started when waiting.
  - A failed claim goes back to waiting; a second failure makes it `needs_handler`. A claim that already has a decision is never reset.
  - Runs, to-do lists and the agent's instructions (`backend/instructions/run.md`, `claim.md`). The wording and the manual are served by section.
  - A restart changes nothing: open claims and runs stay as they are. A run first carries on every claim in progress, then works the queue, and an unfinished run is finished by the next one. The backend counts a run's claims against its cap.
- `agent/`: the claim agent is a LangGraph graph in `harness.py` (agent, tools, decide, sign_off, pay), with progress saved after every step by the Postgres checkpointer. It pays every approval, and pauses with `interrupt()` when the backend says a payout needs sign-off. The run agent is a `create_agent` whose tools (`tools.py`) read the run from their context. `uv run -m agent CLM-...` picks up a signed-off claim.
- `backend/payout.py`: UnderCover's payout rules, which the claim agent reaches through its `calculate_payout` tool.
- Each claim's work is traced in Langfuse, in a session named after the claim and its thread, when the Langfuse keys are set. `start_claim` issues the thread id.
- `agent/service.py`: the agent's web service, which `npm run dev` starts on `UNDERCOVER_AGENT` (port 8002). The backend asks it to run the queue or a claim, and to pick a claim up after a sign-off. If it is not running, the sign-off stands and the next run pays.
- `dashboard/`: the queue with state counts, the run panel with the to-do list and summary, each claim in full with its steps and the sections read, sign-off and payment, and the read-only instructions.
- `e2e/`: Playwright tests of the queue, a claim, the instructions, a capped run, sign-off and a single-claim run.

## API

`GET /api/claims`, `/api/claims/waiting`, `/api/claims/{id}`, `/api/policies/{id}`, `/api/plans/{plan}`, `/api/customers/{id}`, `/api/handlers`, `/api/policy-wording[/{n}]`, `/api/claims-manual[/{n}]`, `/api/instructions`, `/api/claims/in-progress`, `/api/runs/latest`, `/api/runs/{id}`, `/api/agent`. Writes: `POST /api/claims/{id}/payout`, `/start`, `/steps`, `/decision`, `/fail`, `/sign-off`, `/payment`, `/run`; `POST /api/runs`, `POST /api/runs/{id}/start`, `POST /api/runs/{id}/claims`, `PUT /api/runs/{id}/todos`, `POST /api/runs/{id}/finish`. See `/docs` on the running backend.

## How to run it

- `uv sync` and `npm install`, then `npm run dev` starts the backend, the agent's service and the dashboard. The agent's service does not reload on a change: restart `npm run dev` after editing `agent/`. The database is created on first start. With `DATABASE_URL` in `.env` it is on Supabase.
- `npm run reseed` rebuilds our tables from `data/`, on the database in `.env`.
- From the dashboard: Run queue with a cap, or Run agent on one waiting claim.
- From the command line, with the backend running: `uv run -m agent --max-claims 5` works at most five claims; `uv run -m agent CLM-1001` works one, or picks it up after a sign-off; no argument works the whole queue. It first carries on claims that were stopped or signed off, and refuses to start while the agent's service is working.
- For a live run, reseed first and cap the run at five claims. `MODEL_NAME` overrides the default model.
- `npm run check` runs every check.

## Checked live

On 2026-12-08, on Supabase with the default model, reseeding first:

- A run capped at five decided five claims and left 20 waiting. CLM-1003 ($3,750) waited for sign-off.
- Signed off in the dashboard, it showed as paid after 4.7 seconds, with the handler and time.
- A command-line run killed partway through a claim was finished by the next one: same thread, no extra attempt, one decision and one payment.
- 11 database connections for user `postgres`, and traces from before and after the sign-off in the claim's Langfuse session.

## Known limits

- Supabase is in us-east-1, about 170 ms away from this machine for each round trip. A claim page takes about half a second, and sign-off to paid is close to the five-second target.
- Stopped and signed-off claims carry on when a run starts or a sign-off arrives, not when the service starts.
- A command-line run and the dashboard are not locked against each other: the command line checks that the service is idle only as it starts.
