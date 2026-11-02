# Plan: the pilot and the harness

`docs/HARNESS.md` builds on a pilot that this branch does not have: `docs/STATUS.md` is still the hello-world skeleton and there is no `docs/PLAN.md`. This plan therefore builds both, in order. Phases 1 to 4 are the pilot from `docs/SPEC.md`; phases 5 and 6 are the harness. Phases 1 to 4 are built so that the harness drops in without rework (for example, the manual is seeded in phase 1 even though the pilot agent does not use it). It follows `docs/TECH_STACK.md`, `docs/CODE_STANDARDS.md`, `docs/PROCESS.md` and `docs/BRAND.md`.

No code is written until you ask me to implement. `data/evals/` is never opened: no code reads it, and a test checks that.

## Decisions to review

1. **Claim state is derived from stored facts.** The backend stores the decision, payout, sign-off, payment, attempts and a started flag, and computes the state. There are five states: `waiting`, `in_progress`, `awaiting_sign_off`, `decided` and a new one, `needs_handler`, for a claim that failed twice. The spec lists four states, so `docs/SPEC.md` is updated. The alternative, recording a refer decision for a claim the agent never judged, would put a made-up decision on the record.
2. **The backend enforces every safety rule, the agent only follows them.** The payment block over $1,000, one decision per claim, one payment per claim, and starting a claim only when it is waiting are all checks in the backend. They hold even if the agent misbehaves or two runs overlap. The limit comes from `data/company.json`.
3. **The harness is built into our own agent with `create_agent`, no new framework.** `deepagents` is already a dependency, but the brief says not to add another agent framework, so I use LangChain's own pieces: `create_agent`, its retry middleware, and ordinary tools.
4. **The run agent and the claim agent are two `create_agent` instances.** The run agent (the orchestrator) has four tools: list claims, update to-do list, work a claim and finish the run. `work_claim` builds a fresh claim agent with its own thread and an empty message history, runs it, and returns one line to the run agent. The run agent never sees a claim's documents, so its context stays small however long the queue is.
5. **The to-do list is a tool that writes to the backend**, not LangChain's `TodoListMiddleware`, whose list lives in agent state where the dashboard cannot reach it. The tool replaces the whole list on each call. Items have a status: `todo`, `in_progress`, `done` or `left_for_handler`.
6. **Code owns the guarantees, the model owns the order.** The model picks which claim to work next and writes the to-do list and summary. Code enforces the cap (`work_claim` refuses once the cap is reached), catches a failed claim, resets it and counts attempts, and checks for missed claims in `finish_run`. A long run cannot depend on a model remembering to do these.
7. **Failures.** `ModelRetryMiddleware` and `ToolRetryMiddleware` retry timeouts and provider errors with backoff inside a claim. If the claim agent still fails, `work_claim` catches it and calls the backend's `fail_claim`. The first failure puts the claim back to `waiting`; the second makes it `needs_handler`. If a claim already has a decision when the failure happens (for example, it crashed after deciding), it keeps that decision and is never reset. At the start of a run, any claim left `in_progress` with no live run (the process was killed) is treated as one failed attempt.
8. **The cap is always a number.** The API takes a required `cap`. The command line and the dashboard fill it in: the CLI flag `--max-claims N` defaults to the size of the queue. A run on one named claim skips the run agent and calls the claim agent directly.
9. **Documents are read by section.** The backend splits `policy_wording.md` and `claims_manual.md` on their `## N. Title` headings. The agent lists the sections, then reads the ones it needs. A callback on the claim agent's tool calls records each step on the claim, including `Read policy wording section 5`, so the log is complete without the model's help.
10. **Instructions live in the backend**, as `backend/instructions/run.md` and `backend/instructions/claim.md`, served read only. The agent loads them at the start of each run and the dashboard shows the same text. They are written from the wording and the manual only.
11. **Model.** Default `deepseek/deepseek-v4.1-flash` with low reasoning effort; `MODEL_NAME` overrides it and then no reasoning effort is sent (the existing behavior).
12. **Brand colors.** `docs/BRAND.md` has changed since the earlier pilot plan in `community_contributions/`, so this plan uses the current palette. The five states take the brand's series order: Sea Green, Marigold, Coral, Cerulean, Raspberry.

## API (planned)

Every operation has an `operation_id`, a one-line docstring and no optional inputs, so lists are unfiltered and the dashboard filters in the browser.

| operation_id | Route | Purpose |
|---|---|---|
| `health` | `GET /api/health` | Existing |
| `list_claims` | `GET /api/claims` | The queue with each claim's state |
| `get_claim` | `GET /api/claims/{claim_id}` | One claim in full: decision, steps, payment, sign-off |
| `get_policy` | `GET /api/policies/{policy_id}` | A policy |
| `get_plan` | `GET /api/plans/{plan}` | A plan's limits |
| `get_customer` | `GET /api/customers/{customer_id}` | Contact details and claim history |
| `list_wording_sections` | `GET /api/policy-wording` | Section numbers and titles |
| `get_wording_section` | `GET /api/policy-wording/{section}` | One section |
| `list_manual_sections` | `GET /api/claims-manual` | Section numbers and titles |
| `get_manual_section` | `GET /api/claims-manual/{section}` | One section |
| `get_instructions` | `GET /api/instructions` | The run and claim instructions |
| `start_claim` | `POST /api/claims/{claim_id}/start` | Mark in progress; 409 unless waiting |
| `add_step` | `POST /api/claims/{claim_id}/steps` | Log a step |
| `record_decision` | `POST /api/claims/{claim_id}/decision` | Decision, payout, explanation, section; 409 if already decided |
| `fail_claim` | `POST /api/claims/{claim_id}/fail` | Count a failed attempt; back to waiting or to needs_handler |
| `sign_off_claim` | `POST /api/claims/{claim_id}/sign-off` | A handler signs off (takes `handler_id`) |
| `pay_claim` | `POST /api/claims/{claim_id}/payment` | Pay an amount; blocked until sign-off over the limit; 409 on a second payment |
| `start_run` | `POST /api/runs` | Create a run with a `cap` and start the run agent in the background |
| `get_latest_run` | `GET /api/runs/latest` | The current or most recent run with its to-do list and summary |
| `set_todos` | `PUT /api/runs/{run_id}/todos` | Replace the run's to-do list |
| `finish_run` | `POST /api/runs/{run_id}/finish` | Save the summary and mark the run complete |
| `run_claim` | `POST /api/claims/{claim_id}/run` | Run the claim agent on one named claim in the background |

## Phase 1: Backend data and read API

SQLite through the standard `sqlite3` module. The seed loader reads `claims`, `policies`, `customers`, `plans`, `handlers`, `company`, the wording and the manual from `data/` on first start, and never `data/evals/`. `npm run reseed` rebuilds the database. The database file is git-ignored. The read routes, the section routes and a first draft of the instructions are included.

- [x] `uv run pytest -q backend` passes, with tests for the seed loader, each read route and the derived state, on a temporary database
- [x] After seeding, the database holds 25 claims, 50 policies, 49 customers, 3 plans and 3 handlers (a test asserts the counts)
- [x] `GET /api/claims` returns 25 claims, all `waiting`
- [x] `GET /api/claims/CLM-1001` returns the story, items and documents, with no decision yet
- [x] `GET /api/policy-wording` and `GET /api/claims-manual` list 12 and 14 sections; `GET /api/claims-manual/9` returns the repeat-claims section
- [x] A test fails if any file under `backend/` or `agent/` mentions `evals`
- [x] A test checks every operation in `/openapi.json` for an `operation_id`, a one-line docstring and no optional parameters
- [x] `uv run ruff format --check`, `uv run ruff check` and `pyright` are clean

## Phase 2: Backend write API and the rules

Add the write operations, the state rules and the run and to-do tables. `record_decision` accepts approve, decline or refer; approve needs a payout and the others need zero. `pay_claim` refuses unless the claim is approved, the amount equals the payout and, over the limit, a handler with `can_approve_over_limit` has signed off. `fail_claim` follows decision 7.

- [x] Tests cover every transition: waiting, in progress, awaiting sign-off, decided, needs handler
- [x] A test approves $1,250 and calls `pay_claim`: the response is 409 and no payment is stored; after `sign_off_claim` by `HND-01` the same call succeeds and the claim is `decided`
- [x] Boundary test: exactly $1,000.00 pays without sign-off, $1,000.01 does not
- [x] `pay_claim` refuses a wrong amount, a declined or referred claim, an unknown claim and a second payment
- [x] `record_decision` on a claim that already has a decision returns 409 and changes nothing
- [x] `start_claim` on a claim that is not waiting returns 409
- [x] `fail_claim`: first call returns the claim to `waiting`, second makes it `needs_handler`, and a claim with a decision is left as it was
- [x] `set_todos` replaces the list and rejects a status other than the four; `finish_run` stores the summary
- [x] With the server running, `curl` through a fresh claim shows the whole flow, and the responses match the tests
- [x] Format, lint and pyright are clean; backend coverage is at least 80%

## Phase 3: The claim agent (the pilot agent)

Replace the hello-world agent. `run(claim_id, thread_id, llm=None)` loads the claim instructions from the backend, calls `start_claim`, runs a `create_agent` with the claim tools and returns the final reply. Tools, each a thin call to one operation: `get_claim`, `get_policy`, `get_plan`, `get_customer`, the four section tools, `record_decision` and `pay_claim`. A callback records each tool call with `add_step`, including which section was read. The claim instructions follow the manual's order of work (section 4), the payout method (section 6) and when to refer, and tell the agent to pay only a payout of $1,000 or less. CLI: `uv run -m agent.main CLAIM_ID`. The model switch from decision 11 is made here.

- [x] Agent tests use a stub chat model with scripted tool calls and make no network call
- [x] A stub run approves a small claim, pays it, and the claim ends `decided` with its steps logged
- [x] A stub run approves $1,250 and tries to pay: the backend's 409 comes back to the model as a tool message, and the claim ends `awaiting_sign_off`
- [x] Stub runs that decline and that refer record the right decision and no payment
- [x] A stub run that reads wording section 3 and manual section 9 shows both as steps on the claim
- [x] The instructions the agent uses equal the text of `GET /api/instructions`
- [x] No agent tool reads a file under `data/`
- [x] The default model is `deepseek/deepseek-v4.1-flash` with low reasoning effort, and `MODEL_NAME` overrides it (unit test on the model factory)
- [x] After `npm run reseed`, one live run on one claim with the real key finishes and the backend shows a decision, an explanation and steps (run once by hand, output reported)
- [x] Format, lint and pyright are clean; agent coverage is at least 80%

## Phase 4: Dashboard, claim page and sign-off

React, Vite and TypeScript, strict and no `any`, styled to `docs/BRAND.md`: Instrument Sans, Instrument Serif for the tagline, JetBrains Mono for ids and money; Sea Green primary; light `#F0F4F5` and dark `#04232E` surfaces with white and black panels; rounded panels, no outlines, no one-edge borders, no heavy gradients; money like $1,250.00. A typed API client in one module and hash routing with no router library.

- **Queue**: a table with id, customer, type, amount claimed and state, plus a count per state.
- **Claim page**: story, items, documents, the policy and the customer history, the decision with payout, explanation and section, and the steps log, refreshed every two seconds while in progress. A Run agent button on a waiting claim calls `run_claim`. On an awaiting sign-off claim, a handler picker and a Sign off and pay button.
- **Instructions page**: the run and claim instructions, read only.

- [x] `vitest` covers the queue, claim page, state labels, money formatting, polling start and stop, the run button, the sign-off flow and the instructions page, with the API mocked
- [x] `npm run check:ts` is clean (Prettier, ESLint, tsc, vitest with 80% coverage)
- [x] Playwright MCP, light mode: the queue shows 25 claims and the state counts add up to 25; screenshot matches the brand (fonts load, no outlines)
- [x] Playwright MCP, dark mode: computed page background is `#04232E`
- [x] Playwright MCP: CLM-1001 opens with its story and documents; the instructions page has no input or textarea
- [x] Playwright MCP with the stub model (backend started with the stub flag): Run agent on a waiting claim shows steps appearing, then a decision
- [x] Playwright MCP: an over-$1,000 claim shows `awaiting_sign_off`, and after sign-off shows `decided` with the payment
- [x] Playwright MCP at 390px wide: no horizontal scroll; no console errors on any page

## Phase 5: The run agent and its harness

The part that answers `docs/HARNESS.md` items 1, 3, 4, 5 and 6 on the agent side.

- `agent.main.run_queue(cap, thread_id, llm=None)` and the CLI `uv run -m agent.main --max-claims N`; no argument runs the whole queue (decision 8), a claim id still runs one claim.
- Run agent tools: `list_claims`, `update_todos`, `work_claim(claim_id)`, `finish_run(summary)`. `work_claim` refuses past the cap, runs a fresh claim agent on thread `claim-<id>-<attempt>`, and returns one line: the decision and payout, or what went wrong.
- `work_claim` catches a claim agent failure, calls `fail_claim` and returns the failure as its one line. The run carries on.
- `finish_run` calls the backend: if any waiting claim remains and the cap is not reached, it refuses and lists them. A run that ends anyway is marked incomplete with the missed ids.
- Retry middleware on both agents, and a call limit on the run agent so a loop cannot run for ever.
- Startup recovery of orphaned in-progress claims.
- `backend/instructions/run.md` and `claim.md` written from the wording and the manual, covering the manual items the wording misses: third claim in 12 months, wild animals, meals without receipts. The claim agent is told to read only the sections it needs.

- [x] Stub test: a run with cap 5 on 25 waiting claims works exactly 5 and leaves 20 `waiting`
- [x] Stub test: the to-do list is stored by `update_todos` with the four statuses and ends with every item `done` or `left_for_handler`
- [x] Stub test: the run agent's message history holds only one-line claim reports, never a claim's documents (assert the sizes)
- [x] Stub test: a claim agent that raises on one claim does not stop the run; that claim is `waiting` with 1 attempt and no other claim is affected
- [x] Stub test: a claim that fails, returns to the queue and is tried again in the same run succeeds on the second try
- [x] Stub test: a claim that fails twice ends `needs_handler`
- [x] Stub test: a claim that failed after deciding keeps its decision and is not reset, decided twice or paid twice
- [x] Stub test: `finish_run` with a missed waiting claim inside the cap refuses, and with the cap reached it accepts
- [x] Stub test: an orphaned in-progress claim at run start is counted as a failed attempt
- [x] Retry tests: a stub that times out once and then answers does not count as a failed claim
- [x] A test checks that the instructions never mention `data/evals/`, and a grep shows nothing in them copied from it
- [x] Format, lint and pyright are clean; agent coverage is at least 80%

## Phase 6: Run page, live run, docs and the final check

Dashboard items 2 and 3 of the brief (the to-do list and the steps), the instructions item (7), and the documents.

- The queue page gets a Run queue control with a cap field and a to-do list panel for the latest run (status shown with the brand colors), polling every two seconds while the run is going, plus the run summary and the missed claim notice if the run was incomplete. `needs_handler` joins the state counts. The claim page shows the sections the agent read.
- `e2e/` Playwright tests on a backend with a temporary database and the stub model: queue, claim detail, run agent, sign-off, instructions, a capped run with the to-do list filling in and the other claims left waiting.
- `docs/SPEC.md` (manual no longer "Not for now", the run, the to-do list and `needs_handler`), `docs/TECH_STACK.md` (harness, model) and `docs/STATUS.md` (what is built, the API, how to run and reseed, how to run a capped run) are brought up to date. A short `README.md` section if needed.

- [x] `vitest` covers the to-do list panel, the cap control, polling, the summary and the sections-read list; `npm run check:ts` is clean
- [x] Playwright MCP with the stub model: Run queue with cap 5 shows the to-do list filling in and being ticked off, 5 claims move to a final state and 20 stay waiting
- [x] Live check: after `npm run reseed`, a run capped at five claims on the default model works five claims on its own; the dashboard shows the to-do list and, on each claim, its steps including the sections read; the other 20 stay waiting (run once by hand, results reported)
- [x] `npm run e2e` passes, covering the flows above
- [x] `npm run check` passes from a clean checkout state
- [x] `docs/SPEC.md`, `docs/TECH_STACK.md` and `docs/STATUS.md` describe the product as it now is
- [x] `git status` shows no database file, no `.env` and no change to `data/evals/`
- [x] Every phase is ticked off here and committed with the hook passing, no `--no-verify`

## Notes

- The pilot's own plan, `docs/PLAN.md`, is not written: the pilot is phases 1 to 4 here. The earlier draft in `community_contributions/marcelo_pereira/PLAN.md` was a starting reference only.
- Live runs reseed first and cap at five claims, as the brief says. I will not run the whole queue on the live model.
- Checking the agent against `data/evals/` stays out of scope, as in the spec.
- If the live model struggles with the manual lookup, I will change the instructions, not the evals.

## Open questions for you

- `needs_handler` as a fifth state (decision 1). Say if you would rather show those claims as `waiting` with a flag.
- A sign-off currently pays the claim in the same click. Say if you want sign-off and payment as two separate steps.
