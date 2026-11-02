"""A scripted model for tests and demos: it works claims with no network call."""

import json
import re
from typing import Any
from uuid import uuid4

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

PAYMENT_LIMIT = 1000


def tool_call(name: str, **args: Any) -> AIMessage:  # noqa: ANN401
    """Make a reply that calls one tool."""
    call = {"name": name, "args": args, "id": uuid4().hex}
    return AIMessage(content="", tool_calls=[call])


def results(messages: list[BaseMessage], name: str) -> list[ToolMessage]:
    """Return the tool messages for one tool, oldest first."""
    return [m for m in messages if isinstance(m, ToolMessage) and m.name == name]


class StubModel(BaseChatModel):
    """Approves each claim for the amount claimed, and works the queue in order."""

    tool_names: tuple[str, ...] = ()

    @property
    def _llm_type(self) -> str:
        return "stub"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "StubModel":  # noqa: ANN401, ARG002
        """Remember which tools the agent has, to tell the two agents apart."""
        names = tuple(getattr(t, "name", None) or t["function"]["name"] for t in tools)
        return self.model_copy(update={"tool_names": names})

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,  # noqa: ANN401
    ) -> ChatResult:
        reply = (
            self.queue_reply(messages)
            if "work_claim" in self.tool_names
            else self.claim_reply(messages)
        )
        return ChatResult(generations=[ChatGeneration(message=reply)])

    def claim_reply(self, messages: list[BaseMessage]) -> AIMessage:
        """Read the claim, read two sections, approve it, and pay if allowed."""
        first = next(m for m in messages if isinstance(m, HumanMessage))
        claim_id = str(first.content).split()[-1]
        done = [m.name for m in messages if isinstance(m, ToolMessage)]
        claim = (
            json.loads(str(results(messages, "get_claim")[0].content)) if done else {}
        )
        payout = claim.get("amount_claimed", 0)
        script = [
            ("get_claim", {"claim_id": claim_id}),
            ("get_wording_section", {"section": 3}),
            ("get_manual_section", {"section": 9}),
            (
                "record_decision",
                {
                    "claim_id": claim_id,
                    "decision": "approve",
                    "payout": payout,
                    "explanation": "The loss is covered and the documents are on file.",
                    "policy_section": "Policy wording section 3",
                },
            ),
        ]
        if len(done) < len(script):
            name, args = script[len(done)]
            return tool_call(name, **args)
        if len(done) == len(script) and payout <= PAYMENT_LIMIT:
            return tool_call("pay_claim", claim_id=claim_id, amount=payout)
        return AIMessage(content=f"Approved ${payout:,.2f}.")

    def queue_reply(self, messages: list[BaseMessage]) -> AIMessage:
        """List the claims, then plan, work and tick off one claim at a time."""
        listed = results(messages, "list_claims")
        if not listed:
            return tool_call("list_claims")
        first = next(m for m in messages if isinstance(m, HumanMessage))
        cap = int(re.search(r"cap is (\d+)", str(first.content))[1])  # type: ignore[index]
        claims = json.loads(str(listed[0].content))
        ids = [c["claim_id"] for c in claims if c["state"] == "waiting"][:cap]
        reports = results(messages, "work_claim")
        worked = len(reports)
        more = (
            worked < len(ids) and not str(reports[-1].content).startswith("Refused")
            if worked
            else bool(ids)
        )
        last = messages[-1]
        name = last.name if isinstance(last, ToolMessage) else ""
        if name == "finish_run":
            return AIMessage(content=f"Worked {worked} claims.")
        if name == "update_todos":
            if more:
                return tool_call("work_claim", claim_id=ids[worked])
            return tool_call("finish_run", summary=f"Worked {worked} claims.")
        current = ids[worked] if more else None
        return tool_call("update_todos", items=self.todos(ids, worked, current))

    @staticmethod
    def todos(ids: list[str], worked: int, current: str | None) -> list[dict[str, str]]:
        """Build the to-do list: done, the claim in progress, then the rest."""
        return [
            {
                "text": claim_id,
                "status": "done"
                if n < worked
                else "in_progress"
                if claim_id == current
                else "todo",
            }
            for n, claim_id in enumerate(ids)
        ]
