# Plan: durable state

The brief is `docs/DURABLE.md`. This plan builds on the harness (`docs/PLAN_HARNESS.md`) and follows `docs/TECH_STACK.md`, `docs/CODE_STANDARDS.md`, `docs/PROCESS.md` and `docs/BRAND.md`. No code is written until you ask me to implement.

> SIDENOTE: For consistency with the course, please read `labs/week2day3.ipynb` and build the solution in the same style as the lab. Where the lab and this brief differ, follow the brief. Include this sidenote in your plan too.

## What changes, in one picture

```
dashboard --> backend (8000) --> agent service (8002)
                 ^    |                 |
                 |    |                 +-- claim graph, queue agent
                 +----|-----------------+   (the agent only uses the backend's API)
                      v                 v
              Supabase, schema "undercover"  <-- checkpoints
                                        |
                                        +--> Langfuse
```

The claim graph:

```
START -> agent <-> tools
           |
         decide --> END                      (declined or referred)
           |------> sign_off -> pay -> END   (backend says it needs sign-off)
           +------> pay -> END
```

## From the lab, and where the brief differs

| Taken from the lab | Changed by the brief or the product |
|---|---|
| `ClaimState`, nodes as plain functions, conditional edges, `StateGraph` | `record_decision` stays a tool, so refusals go back to the model. `decide` reads the recorded decision from the backend instead of using structured output |
| `interrupt()` in its own node, with the payment in a separate node, because a resumed node runs again from the top | The backend says whether a claim needs sign-off. The graph never compares with the limit |
| `PostgresSaver` with `autocommit`, `prepare_threshold=0`, `dict_row` and `search_path`; `durability="sync"` | A pool of 4 connections, schema `undercover`, and the in-memory saver when there is no `DATABASE_URL` |
| A `payments` table whose key is the claim, so a claim is paid once, with who approved it | The same table in the backend, with who signed off and when |
| The thread's state is found by its id | The thread id is the claim id plus a random part, so a failed claim can start afresh |
| `calculate_payout` as a `@tool(parse_docstring=True)` | The rules move into the backend and the tool calls them |
| Langfuse `CallbackHandler` (Week 2 Day 1) | One session per claim thread |

## Earlier shortcuts to fix first

I checked these against the code. The work builds on each of them.

1. **`agent/models.py` calls `load_dotenv(override=True)` on import.** With `DATABASE_URL` in `.env`, any test or backend process that imports the agent would reach Supabase, and a test reseed would wipe it. The npm scripts pass `.env` with `uv run --env-file .env`, and only `agent/__main__.py`, the command line, calls `load_dotenv`.
2. **Two settings for one address.** The agent reads `UNDERCOVER_BACKEND_URL` and the dashboard reads `UNDERCOVER_BACKEND_PORT`. Standard 7 wants one: `UNDERCOVER_API`.
3. **The backend runs the agent in its own process.** It moves to the agent service.
4. **A restart counts as a failure.** The backend's startup and `create_run` both fail open claims. The brief says the opposite, so both go.
5. **The queue agent's tools are methods bound to a `QueueRun` object, and the cap and the missed-claims check are counted in memory.** The tools move to `tools.py` and read a `RunContext` through `ToolRuntime` (standards 10 and 11). The backend records which claims a run has taken and enforces the cap and the missed-claims check (standard 9), so a restarted run still knows.
6. **The stub model branches on `"Refused"` in a reply** (standard 12). Refusals become tool errors and the stub reads the tool message's `status`.

`docs/REVIEW_HARNESS.md` says some of these were already fixed, but this branch's code does not have those fixes and the commits it names are not in the repo.

## Module layout

| Module | Job |
|---|---|
| `backend/main.py` | The routes and the claim rules |
| `backend/db.py` | The SQLAlchemy engine, tables, seed and claim state |
| `backend/payout.py` | New: the payout rules from `labs/week2day1_payout.py` |
| `backend/agent_service.py` | New: the one client for the agent service |
| `agent/api.py` | The one client for the backend |
| `agent/tools.py` | Every tool for both agents, and their contexts |
| `agent/harness.py` | The model, the checkpointer, tracing, the claim graph (state, nodes, edges, step log), the queue agent, and the entry points `work_claim`, `carry_on` and `run_queue` |
| `agent/service.py` | New: the web service, the fourth part |
| `agent/__main__.py` | `uv run -m agent` |
| `agent/stub.py` | The scripted model |

`claim.py`, `runner.py`, `models.py` and `main.py` go. The claim graph lives in `harness.py`, where the claim agent and its middleware were, so the agent keeps the brief's four parts: the backend client, the tools, the harness and the service. Against the standards: the tools stay thin, the backend owns the rules (payout, cap, sign-off, repeats), the harness holds the model and the agents, each service has one client, and addresses come from the environment.

## Database changes

Every table is in the `undercover` schema on Postgres and in the one file on SQLite. The seed and the checkpointer's setup both run `CREATE SCHEMA IF NOT EXISTS undercover`.

| Table | Change |
|---|---|
| `claims` | Adds `thread_id`, `signed_off_at`; loses `paid_amount` |
| `payments` | New: `claim_id` (key), `amount`, `signed_off_by`, `signed_off_at`, `paid_at` |
| `run_claims` | New: `run_id`, `claim_id` (key on both), the claims a run has taken |
| Checkpointer's tables | Created by `PostgresSaver.setup()` |

`get_claim` returns `thread_id`, `signed_off_by`, `signed_off_at` and `payment` (or null) in place of `paid_amount`.

## Decisions to review

1. **All agent work goes to the agent service**, including the Run queue and Run agent buttons, not only sign-offs. One process then works the claims and holds the checkpointer, which keeps each process within 4 connections and matches the cloud.
2. **`uv run -m agent` still works claims in its own process**, as today. It refuses to start while the service reports that it is working. The service cannot see a command-line run, so do not click Run while one is going. The backend still guarantees one decision and one payment.
3. **Stopped work carries on when a run starts** (or a sign-off arrives), not when the service starts. No model money is spent without someone asking.
4. **"Stopped" is not "failed".** A claim is stopped if it is `in_progress` and nothing is working it: it keeps its thread and attempts. Only `start_claim` issues a new thread.
5. **What happens after an error depends on whether there is a decision.** Before a decision, the agent calls `fail_claim`, the claim goes back to waiting, and its next start gets a new thread, so it starts afresh. After a decision, `fail_claim` changes nothing, as today, and the claim keeps its thread. The next run resumes the thread at the node that failed, which is the pay step, so an approved claim is never left unpaid.
6. **A stopped run is finished by the next one.** `create_run` returns the unfinished run, with its own cap, and the dashboard says so. The queue agent needs no checkpointer: the run's taken claims and to-do list are in the backend, and a fresh queue agent picks them up. The service refuses a second live run.
7. **`in_progress` now covers any approval not yet paid**, unless it is waiting for sign-off. That covers the brief's gap between sign-off and payment, and a stop between decision and payment. `decided` means declined, referred or paid.
8. **A repeat is the same decision and payout, or a second payment of the same amount.** The backend returns the claim. Anything different is still a 409. A step that ran twice can appear twice in the step log, since the work did happen twice.
9. **The graph replaces the middleware**, using LangGraph's own pieces:
   - `RetryPolicy` on the model and tools nodes, in place of the retry middleware
   - a model call count in the state, at most 30, which survives a restart
   - `ToolNode(wrap_tool_call=...)` to log each tool call as a step, in place of the `StepLog` callback
   - refusals come back as tool messages, as now, because the tools handle their own `ToolException`
   - the `decide` node raises when the model stopped without recording a decision, so it counts as a failure, as today
10. **The claim graph runs with a fresh context.** I checked LangGraph: a graph called inside another agent's tool inherits that agent's run settings and becomes its subgraph. Its `interrupt()` would then stop the queue run, and its checkpoints would be saved inside the queue run's records, where `carry_on` could not find them. `work_claim` and `carry_on` call the graph in a fresh `contextvars.Context()`.
11. **The payout tool takes the claim's policy from the context**, so the model cannot choose a policy. All line fields are required, because the API allows no optional inputs.
12. **Reseeding drops and rebuilds only our own tables.** Old checkpoints stay but are never read again, because thread ids are random.

## API changes

| operation_id | Route | Change |
|---|---|---|
| `calculate_payout` | `POST /api/claims/{claim_id}/payout` | New: benefit, lines, paid by others; returns the calculation, payout and whether it needs sign-off |
| `take_claim` | `POST /api/runs/{run_id}/claims` | New: record a claim against a run; 409 past the cap; a repeat is accepted |
| `list_in_progress_claims` | `GET /api/claims/in-progress` | New: the claims to carry on |
| `get_agent_status` | `GET /api/agent` | New: whether the agent service is up and working, from its health check |
| `start_claim` | `POST /api/claims/{claim_id}/start` | Also issues and returns a new thread id |
| `record_decision` | existing | A repeat returns the claim |
| `pay_claim` | existing | Writes the payment with who signed off and when; a repeat returns the claim |
| `sign_off_claim` | existing | Records who and when, then tells the agent. No payment |
| `create_run` | existing | Returns an unfinished run if there is one |
| `finish_run` | existing | Works out the missed claims itself, and refuses `complete` while waiting claims remain inside the cap |
| `start_run`, `run_claim` | existing | Forward to the agent service; 503 if it is not running |

Agent service: `GET /health` (says whether it is working), `POST /runs/{run_id}`, `POST /claims/{claim_id}/run` and `POST /claims/{claim_id}/resume`. Each POST answers at once and works in a background thread.

## Phase 1: Settings and the payout rules

Fix shortcuts 1 and 2. Move the payout rules into `backend/payout.py`, with the approval limit and meal allowance from `data/company.json`. Add the operation and the `calculate_payout` tool with the lab's argument descriptions. Update the claim instructions to use it, as a goal and not a script.

- [x] Tests cover the payout rules: item limits, electronics add-on, cash, hotel rooms, meals without receipts, others' payments, deductible, benefit maximum, never below zero
- [x] `POST /api/claims/{id}/payout` returns the same calculation as `work_out_payout` in the lab file for the same input
- [x] A test changes the approval limit and `needs_sign_off` follows it
- [x] A stub claim run calls the tool and logs a "Worked out the payout" step
- [x] A test imports the agent with a `.env` present and finds `DATABASE_URL` unset
- [x] `UNDERCOVER_API` is the only backend address setting in the agent, Vite and Playwright
- [x] The API rules test also checks nested request models for optional fields
- [x] Live check of the instructions change, on SQLite: reseed, a run capped at five, and the decisions and payouts compared with the harness build's (all five the same: $420, $580, $3,750 held, $186, $243)
- [x] `npm run check` is green

## Phase 2: Tracing

`start_claim` issues the thread id. Each claim invocation gets a Langfuse handler with the thread id as its session, only when the Langfuse keys are set, and flushes when it ends. The queue agent is not traced: the brief asks for claims.

Two things found on this machine before building:
- HTTPS to Langfuse fails Python's certificate check but passes with Windows' certificates, so the agent's entry points call `truststore.inject_into_ssl()`, and `truststore` joins the dependencies.
- Langfuse Cloud removed `GET /api/public/traces`, so the checks read `api.observations.get_many(session_id=...)` and allow a few minutes for new data.

- [x] Tests: with no keys, no handler is attached; with keys, the config carries the thread id as the session
- [x] A failed claim's next attempt gets a different thread id
- [x] After a reseed, one live claim run appears in Langfuse's API under its session id
- [x] `npm run check` is green

## Phase 3: Supabase

Rewrite the queries in SQLAlchemy Core and add the database changes above. With `DATABASE_URL` set, use Postgres with `search_path=undercover`, a pool of 4 and no overflow; without it, SQLite as now. `npm run reseed` and the backend's dev script pass `.env`. Add `sqlalchemy` to the project's dependencies. Tests and the end-to-end setup clear `DATABASE_URL`.

- [x] The existing tests pass on SQLite with no change in behaviour
- [x] A unit test checks the Postgres engine's pool: 4 connections, no overflow, `search_path=undercover`
- [x] `npm run reseed` works twice in a row on Supabase
- [x] The Supabase MCP server shows the tables in `undercover`, with 25 claims, 50 policies, 49 customers, 3 plans and 3 handlers
- [x] With `npm run dev`, the queue lists 25 waiting claims from Supabase (Playwright MCP)
- [x] With `npm run dev` and the queue page open, the product holds at most 4 connections (the Supabase MCP server counted 5 for user `postgres`: 2 the backend's, 1 Supabase's `pg_net`, 2 left open by the lab notebook)
- [x] `npm run check` is green with `.env` moved away

## Phase 4: The claim graph, the pause and the payment

Build the claim graph in `harness.py` as drawn above, with decisions 5 and 7 to 10, and the Postgres checkpointer on its own pool of 4. Remove the `pay_claim` tool and the paying rules from the claim instructions. The backend gets the `payments` table, repeats that count as done, and a sign-off that records who and when but no longer pays. `carry_on` resumes a signed-off claim: `uv run -m agent CLM-…` on that claim pays it. Until Phase 6 a sign-off is picked up only this way, and live runs use the command line, so the backend still holds no checkpointer.

- [x] Stub test: a payout at or under the limit is paid by the graph, once, and the payment has no sign-off
- [x] Stub test: a payout over the limit pauses the graph, with the claim `awaiting_sign_off` and unpaid
- [x] Stub test: after a sign-off, `carry_on` pays once, and the payment records who signed off and when; a second `carry_on` changes nothing
- [x] Stub test: an over-limit claim worked from the queue agent pauses that claim, a fresh `carry_on` call sees the pause, and the run carries on and completes
- [x] Stub test: a claim that errors in the pay step keeps its decision and thread, and the next `carry_on` pays it
- [x] Stub test: a claim that errors before a decision starts afresh on a new thread
- [x] Stub test: a repeated decision or payment returns the claim; a different one is refused
- [x] Stub tests: refusals reach the model, a timeout is retried, the 31st model call fails the claim, a model that stops without a decision fails the claim, and every tool call is a step
- [x] Live, after a reseed: an over-limit claim run from the command line pauses, and the Supabase MCP server shows its checkpoints in `undercover.checkpoints`; after a sign-off with `curl`, the command line pays it
- [x] Live check of the instructions change: reseed, a run capped at five, and the decisions and payouts compared with Phase 1's
- [x] `npm run check` is green

## Phase 5: Work that survives a restart

Fix shortcuts 4 to 6. `carry_on` also continues a stopped claim from its last step, or starts the graph on the same thread if nothing was saved. A run first carries on every `in_progress` claim, then works the queue. `take_claim` and `finish_run` give the backend the cap and the missed-claims check. `create_run` returns a stopped run (decision 6). The backend's startup no longer fails open claims or runs.

- [x] Stub test: a claim stopped partway (`KeyboardInterrupt`) carries on with the same thread and attempts, does not repeat finished steps, and ends with one decision
- [x] Stub test: a stopped run is finished by the next one, within its original cap
- [x] Stub test: `take_claim` refuses past the cap and accepts a repeat; `finish_run` refuses `complete` with a missed claim inside the cap
- [x] Stub tests: the queue agent's tools read the run from the context, and the stub never reads a refusal's text
- [x] A backend restart leaves open claims and runs as they were
- [x] Live: a command-line run killed after a claim's first steps carries on with the same thread next time, attempts unchanged, one decision
- [x] `npm run check` is green

## Phase 6: The service and sign-off

Add `service.py` and `backend/agent_service.py`. `npm run dev` starts the service on the port in `UNDERCOVER_AGENT`, without auto-reload. A lock per claim stops two threads working one claim, so a sign-off that arrives before the graph has paused waits for it. A sign-off is saved first, then the backend tells the agent in a background task; if the agent cannot be reached, the sign-off stands.

On the dashboard:
- The button becomes "Sign off". The claim shows `in_progress` until it is paid, then the payment with the handler's name and the time of the sign-off.
- Run queue is enabled when the agent is not working, so a stopped run can be finished. It is also enabled when only stopped claims are left. When it would finish a stopped run, the panel says which run and its cap.

The end-to-end tests start the real service on port 8003 with the stub model and the in-memory saver. It stands in for the one `npm run dev` starts, and talks to the end-to-end backend on 8100. There is no separate stand-in file.

- [x] Python test: with the service unreachable, the sign-off is saved, and the next run pays the claim
- [x] Python test: a resume that arrives while the claim is still being worked pays after the pause
- [x] Python test: `get_agent_status` reports the service up, working or down
- [x] Vitest: the sign-off calls only sign-off; the payment shows the handler and time; Run queue is enabled for a stopped run and says which run it finishes
- [x] End-to-end: after Sign off, the claim shows "In progress" and then the payment from the service on 8003
- [x] End-to-end: the capped run and the single-claim run still pass through the service on 8003
- [x] `npm run dev` starts all three on Windows
- [x] `npm run check` is green with `.env` moved away

## Phase 7: Live checks and documents

Live runs use the real model, so reseed first and cap at five claims. I expect a few cents of OpenRouter spend across the plan. Update `docs/SPEC.md` (only the section on working the queue), `docs/TECH_STACK.md`, `docs/PROCESS.md` and `docs/STATUS.md`.

- [ ] A run capped at five works five claims, and one over the limit waits for sign-off
- [ ] Signed off through the Playwright MCP server, it shows as paid within five seconds with the handler and time
- [ ] A run killed after a claim's first steps carries on with the same thread, attempts unchanged, one decision
- [ ] During the live run, the Supabase MCP server counts no more than 12 connections for user `postgres` in `pg_stat_activity`
- [ ] Langfuse's API shows traces from before and after the sign-off in the held claim's session
- [ ] The four documents describe the product as it now is
- [ ] The whole build is reviewed against `docs/CODE_STANDARDS.md`, and `npm run check` is green

## Open questions for you

The plan takes the first answer unless you say otherwise.

- Should stopped and signed-off claims carry on only when a run starts (decision 3), or also as soon as the agent service starts?
- Is it enough that a command-line run and the dashboard are not fully coordinated (decision 2)? Closing that gap needs a lock in the database.
