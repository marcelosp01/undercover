# Tech stack

- `backend/`: FastAPI and SQLite. Every API operation has an `operation_id`, a one-line docstring and no optional inputs. Paying a claim is a separate operation that takes the amount. The backend enforces the payment block, one decision and one payment per claim, and the retry rules.
- `agent/`: LangChain's `create_agent` on OpenRouter, built into our own harness with no other agent framework. A run agent works the queue and hands each claim to a claim agent, a fresh `create_agent` with its own history. Both use LangChain's retry and call-limit middleware. The agent reaches claims, the wording, the manual and its instructions only through the backend's API. It uses `deepseek/deepseek-v4.1-flash` with low reasoning effort by default, or the model in the environment variable `MODEL_NAME` if set, such as `openrouter/free`. Tests and the end-to-end suite use a scripted stub model, switched on by `UNDERCOVER_STUB`.
- `dashboard/`: React, Vite and TypeScript.
- `e2e/`: Playwright tests, on their own ports and database with the stub model.
- `data/`: the business data the backend starts from. The agent never sees `data/evals/`, which holds the answer key.

Python 3.12 with uv, all in the root `pyproject.toml`. Node 26. The OpenRouter key is `OPENROUTER_API_KEY` in `.env`.
