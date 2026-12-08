"""What both agents share: retries, call limits, the step log and tracing."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID

import httpx
from langchain.agents.middleware import (
    AgentMiddleware,
    ModelCallLimitMiddleware,
    ModelRetryMiddleware,
    ToolRetryMiddleware,
)
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.runnables import RunnableConfig
from langfuse import get_client
from langfuse.langchain import CallbackHandler

from agent.api import call

RETRY_DELAY = 1.0
RETRIES = 2


def middleware(call_limit: int) -> list[AgentMiddleware[Any, Any]]:
    """Retry timeouts and provider errors, and stop an agent that loops."""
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


@contextmanager
def tracing(
    thread_id: str, *callbacks: BaseCallbackHandler
) -> Iterator[RunnableConfig]:
    """Give the config for work on a claim, traced in the thread's Langfuse session.

    Nothing is traced without the Langfuse keys.
    """
    if not os.getenv("LANGFUSE_PUBLIC_KEY"):
        yield {"callbacks": [*callbacks]}
        return
    try:
        yield {
            "callbacks": [*callbacks, CallbackHandler()],
            "metadata": {"langfuse_session_id": thread_id},
        }
    finally:
        get_client().flush()


def describe(tool: str, args: dict[str, Any]) -> tuple[str, str] | None:
    """Say in a few words what a tool call does, as a (kind, text) pair."""
    texts = {
        "get_claim": ("action", "Read the claim"),
        "get_policy": ("action", f"Read the policy {args.get('policy_id')}"),
        "get_plan": ("action", f"Read the {args.get('plan')} plan"),
        "get_customer": ("action", "Read the customer's claim history"),
        "list_wording_sections": ("action", "Listed the policy wording sections"),
        "list_manual_sections": ("action", "Listed the claims manual sections"),
        "get_wording_section": (
            "read",
            f"Read policy wording section {args.get('section')}",
        ),
        "get_manual_section": (
            "read",
            f"Read claims manual section {args.get('section')}",
        ),
        "calculate_payout": ("action", "Worked out the payout"),
        "record_decision": (
            "action",
            f"Recorded the decision: {args.get('decision')}, "
            f"payout ${float(args.get('payout') or 0):,.2f}",
        ),
        "pay_claim": (
            "action",
            f"Asked to pay ${float(args.get('amount') or 0):,.2f}",
        ),
    }
    return texts.get(tool)


class StepLog(BaseCallbackHandler):
    """Records each tool call on the claim, so the log never depends on the model."""

    def __init__(self, claim_id: str) -> None:
        self.claim_id = claim_id

    def on_tool_start(
        self,
        serialized: dict[str, Any],
        input_str: str,
        *,
        run_id: UUID,
        inputs: dict[str, Any] | None = None,
        **kwargs: Any,  # noqa: ANN401
    ) -> None:
        """Log the tool call as a step."""
        step = describe(serialized["name"], inputs or {})
        if step:
            kind, text = step
            call(
                "POST",
                f"/api/claims/{self.claim_id}/steps",
                {"kind": kind, "text": text},
            )
