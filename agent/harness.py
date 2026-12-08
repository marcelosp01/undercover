"""The agent's harness: the model, saved progress, tracing and both agents."""

import atexit
import contextvars
import logging
import os
import threading
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from functools import cache, partial
from typing import Annotated, Any, TypedDict, cast

import httpx
from langchain.agents import create_agent
from langchain.agents.middleware import (
    AgentMiddleware,
    ModelCallLimitMiddleware,
    ModelRetryMiddleware,
    ToolRetryMiddleware,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AnyMessage, HumanMessage, SystemMessage
from langchain_core.runnables import Runnable, RunnableConfig
from langchain_openai import ChatOpenAI
from langfuse import get_client
from langfuse.langchain import CallbackHandler
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.prebuilt import ToolNode
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.runtime import Runtime
from langgraph.types import Command, RetryPolicy, interrupt
from psycopg import Connection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import ConnectionPool
from pydantic import SecretStr

from agent.api import call
from agent.tools import (
    CLAIM_TOOLS,
    RUN_TOOLS,
    ClaimContext,
    RunContext,
    add_step,
    describe,
    report,
)

logger = logging.getLogger(__name__)

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash"
SCHEMA = "undercover"
POOL_SIZE = 4
RETRY_DELAY = 1.0
RETRIES = 2
CLAIM_CALL_LIMIT = 30
CALLS_PER_CLAIM = 6


def model() -> ChatOpenAI:
    """Return the model named in MODEL_NAME, or DeepSeek V4.1 Flash by default."""
    name = os.getenv("MODEL_NAME")
    return ChatOpenAI(
        model=name or DEFAULT_MODEL,
        base_url=OPENROUTER_BASE_URL,
        api_key=SecretStr(os.environ["OPENROUTER_API_KEY"]),
        reasoning_effort=None if name else "low",
    )


def default_llm() -> BaseChatModel:
    """Return the model, or the scripted stub when UNDERCOVER_STUB is set."""
    if os.getenv("UNDERCOVER_STUB"):
        from agent.stub import StubModel  # noqa: PLC0415

        return StubModel()
    return model()


@cache
def checkpointer() -> BaseCheckpointSaver[str]:
    """Save progress in Postgres when DATABASE_URL is set, otherwise in memory."""
    url = os.getenv("DATABASE_URL")
    if not url:
        return InMemorySaver()
    pool = ConnectionPool(
        url,
        connection_class=Connection[DictRow],
        min_size=1,
        max_size=POOL_SIZE,
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
            "options": f"-c search_path={SCHEMA}",
            "keepalives": 1,
            "keepalives_idle": 30,
            "keepalives_interval": 10,
        },
        max_lifetime=1800,
        open=True,
    )
    atexit.register(pool.close)
    with pool.connection() as connection:
        connection.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    saver = PostgresSaver(pool)
    saver.setup()
    return saver


@contextmanager
def tracing(thread_id: str) -> Iterator[RunnableConfig]:
    """Give the config for work on a claim, traced in the thread's Langfuse session.

    Nothing is traced without the Langfuse keys.
    """
    if not os.getenv("LANGFUSE_PUBLIC_KEY"):
        yield {}
        return
    try:
        yield {
            "callbacks": [CallbackHandler()],
            "metadata": {"langfuse_session_id": thread_id},
        }
    finally:
        get_client().flush()


class ClaimState(TypedDict):
    """What the claim graph keeps for one claim."""

    messages: Annotated[list[AnyMessage], add_messages]
    model_calls: int
    decision: str
    payout: float
    needs_sign_off: bool


def agent_node(
    state: ClaimState, *, llm: Runnable[Any, AnyMessage], instructions: str
) -> dict[str, Any]:
    """Call the model with the conversation so far, within the call limit."""
    calls = state["model_calls"]
    if calls >= CLAIM_CALL_LIMIT:
        raise RuntimeError(f"The agent reached {CLAIM_CALL_LIMIT} model calls")
    reply = llm.invoke([SystemMessage(instructions), *state["messages"]])
    return {"messages": [reply], "model_calls": calls + 1}


def log_step(request: ToolCallRequest, execute: Any) -> Any:  # noqa: ANN401
    """Record each tool call on the claim, so the log never depends on the model."""
    step = describe(request.tool_call["name"], request.tool_call["args"])
    if step:
        context = cast("ClaimContext", request.runtime.context)
        add_step(context.claim_id, *step)
    return execute(request)


def decide_node(state: ClaimState, runtime: Runtime[ClaimContext]) -> dict[str, Any]:
    """Read the decision the agent recorded, and whether it needs sign-off."""
    claim_id = runtime.context.claim_id
    claim = call("GET", f"/api/claims/{claim_id}")
    if claim["decision"] is None:
        raise RuntimeError("The agent finished without recording a decision")
    needs_sign_off = claim["state"] == "awaiting_sign_off"
    if needs_sign_off:
        add_step(claim_id, "action", "Waiting for a handler to sign off")
    return {
        "decision": claim["decision"]["decision"],
        "payout": claim["decision"]["payout"],
        "needs_sign_off": needs_sign_off,
    }


def sign_off_node(state: ClaimState, runtime: Runtime[ClaimContext]) -> None:
    """Wait for a handler. A resumed node runs again from the top."""
    claim_id = runtime.context.claim_id
    interrupt({"claim_id": claim_id, "payout": state["payout"]})
    add_step(claim_id, "action", "Picked the claim back up after sign-off")


def pay_node(state: ClaimState, runtime: Runtime[ClaimContext]) -> None:
    """Pay the claim. The backend treats a repeat as done."""
    claim_id = runtime.context.claim_id
    call("POST", f"/api/claims/{claim_id}/payment", {"amount": state["payout"]})


def after_agent(state: ClaimState) -> str:
    """Run the tools the model asked for, or move on to the decision."""
    return "tools" if getattr(state["messages"][-1], "tool_calls", None) else "decide"


def after_decide(state: ClaimState) -> str:
    """Pay an approval, after a sign-off if the backend says it needs one."""
    if state["decision"] != "approve":
        return END
    return "sign_off" if state["needs_sign_off"] else "pay"


def claim_graph(llm: BaseChatModel) -> CompiledStateGraph[Any, Any, Any, Any]:
    """Build the claim agent, with the backend's instructions."""
    agent = partial(
        agent_node,
        llm=llm.bind_tools(CLAIM_TOOLS),
        instructions=call("GET", "/api/instructions")["claim"],
    )
    retry = partial(
        RetryPolicy,
        max_attempts=RETRIES + 1,
        initial_interval=RETRY_DELAY,
        jitter=False,
    )
    builder = StateGraph(ClaimState, context_schema=ClaimContext)
    builder.add_node("agent", agent, retry_policy=retry(retry_on=Exception))
    builder.add_node(
        "tools",
        ToolNode(CLAIM_TOOLS, wrap_tool_call=log_step),
        retry_policy=retry(retry_on=(httpx.TransportError, httpx.HTTPStatusError)),
    )
    builder.add_node("decide", decide_node)
    builder.add_node("sign_off", sign_off_node)
    builder.add_node("pay", pay_node)
    builder.add_edge(START, "agent")
    builder.add_conditional_edges("agent", after_agent, ["tools", "decide"])
    builder.add_edge("tools", "agent")
    builder.add_conditional_edges("decide", after_decide, ["sign_off", "pay", END])
    builder.add_edge("sign_off", "pay")
    builder.add_edge("pay", END)
    return builder.compile(checkpointer=checkpointer())


def run_graph(claim_id: str, llm: BaseChatModel | None) -> None:
    """Take a claim in progress as far as it can go, from where its thread got to."""
    claim = call("GET", f"/api/claims/{claim_id}")
    if claim["state"] != "in_progress":
        return
    try:
        graph = claim_graph(llm or default_llm())
        with tracing(claim["thread_id"]) as trace:
            config: RunnableConfig = {
                **trace,
                "configurable": {"thread_id": claim["thread_id"]},
                "recursion_limit": CLAIM_CALL_LIMIT * 2 + 10,
            }
            saved = graph.get_state(config)
            if saved.interrupts:
                step_input: Any = Command(resume=True)
            elif saved.values:
                step_input = None
            else:
                step_input = {
                    "messages": [HumanMessage(f"Claim {claim_id}")],
                    "model_calls": 0,
                }
            graph.invoke(
                step_input, config, context=ClaimContext(claim_id), durability="sync"
            )
    except Exception as error:
        reason = f"{type(error).__name__}: {error}"[:300]
        call("POST", f"/api/claims/{claim_id}/fail", {"reason": reason})
        raise


claim_locks: defaultdict[str, threading.Lock] = defaultdict(threading.Lock)


def carry_on(claim_id: str, llm: BaseChatModel | None = None) -> None:
    """Carry on with a claim that was stopped or signed off.

    The graph runs in a context of its own: called from the queue agent's tool, it
    would otherwise become part of the queue agent's graph, and pause that too.
    One thread works a claim at a time, so a sign-off that arrives before the graph
    has paused waits for it.
    """
    with claim_locks[claim_id]:
        contextvars.Context().run(run_graph, claim_id, llm)


def work_claim(claim_id: str, llm: BaseChatModel | None = None) -> None:
    """Start a waiting claim on a new thread and work it.

    A claim that fails before it has a decision goes back in the queue, or to a
    handler on the second failure, and the error is raised.
    """
    call("POST", f"/api/claims/{claim_id}/start")
    carry_on(claim_id, llm)


def run_one(claim_id: str, llm: BaseChatModel | None = None) -> str:
    """Work or carry on one named claim and say what happened to it."""
    if call("GET", f"/api/claims/{claim_id}")["state"] == "waiting":
        work_claim(claim_id, llm)
    else:
        carry_on(claim_id, llm)
    return report(claim_id)


def queue_middleware(call_limit: int) -> list[AgentMiddleware[Any, Any]]:
    """Retry timeouts and provider errors, and stop a queue agent that loops."""
    return [
        ModelRetryMiddleware(
            max_retries=RETRIES, on_failure="error", initial_delay=RETRY_DELAY
        ),
        ToolRetryMiddleware(
            max_retries=RETRIES,
            retry_on=(httpx.TransportError, httpx.HTTPStatusError),
            on_failure="error",
            initial_delay=RETRY_DELAY,
        ),
        ModelCallLimitMiddleware(run_limit=call_limit, exit_behavior="error"),
    ]


def carry_on_all(llm: BaseChatModel) -> None:
    """Carry on every claim that was stopped or signed off while the agent was away.

    One claim's problem never stops the others.
    """
    for claim in call("GET", "/api/claims/in-progress"):
        try:
            carry_on(claim["claim_id"], llm)
        except Exception:
            logger.exception("Could not carry on %s", claim["claim_id"])


def run_task(run_id: int) -> str:
    """Say what the queue agent is to do, including what a stopped run had done."""
    run = call("GET", f"/api/runs/{run_id}")
    task = f"Work the queue. The cap is {run['cap']} claims."
    if run["claims"] or run["todos"]:
        taken = " ".join(report(claim_id) for claim_id in run["claims"]) or "none."
        todos = ", ".join(f"{t['text']} ({t['status']})" for t in run["todos"])
        task += (
            " This run was stopped and you are finishing it. Claims already counted "
            f"against the cap, as they stand now: {taken} "
            f"The to-do list so far: {todos or 'empty'}."
        )
    return task


def run_queue(run_id: int, llm: BaseChatModel | None = None) -> None:
    """Carry on what was left, then run the queue agent and save how the run ended."""
    queue_llm = llm or default_llm()
    context = RunContext(run_id, partial(work_claim, llm=queue_llm))
    try:
        carry_on_all(queue_llm)
        limit = CALLS_PER_CLAIM * call("GET", f"/api/runs/{run_id}")["cap"] + 20
        agent = create_agent(
            queue_llm,
            tools=RUN_TOOLS,
            system_prompt=call("GET", "/api/instructions")["run"],
            context_schema=RunContext,
            middleware=queue_middleware(limit),
        )
        agent.invoke(
            {"messages": [{"role": "user", "content": run_task(run_id)}]},
            context=context,
            config={"recursion_limit": limit * 2 + 10},
        )
    except Exception as error:
        context.finish(f"The run stopped early: {error}"[:300], "failed")
        return
    if not context.finished:
        context.finish("The agent ended without a summary.", "incomplete")
