"""The run agent: works the whole queue by handing each claim to a fresh helper."""

from typing import Any, Literal, TypedDict

from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import StructuredTool

from agent.api import api_tool, call
from agent.claim import run
from agent.harness import middleware
from agent.models import default_llm

CALLS_PER_CLAIM = 6


class Todo(TypedDict):
    """One item on the to-do list."""

    text: str
    status: Literal["todo", "in_progress", "done", "left_for_handler"]


class QueueRun:
    """One run on the queue: its cap, the claims worked and the tools."""

    def __init__(self, run_id: int, cap: int, llm: BaseChatModel) -> None:
        self.run_id = run_id
        self.cap = cap
        self.llm = llm
        self.worked: set[str] = set()
        self.finished = False

    def waiting(self) -> list[str]:
        """Return the ids of the claims waiting in the queue."""
        claims = call("GET", "/api/claims")
        return [claim["claim_id"] for claim in claims if claim["state"] == "waiting"]

    def missed(self) -> list[str]:
        """Return the waiting claims the run could still have worked within its cap."""
        return self.waiting() if len(self.worked) < self.cap else []

    def finish(self, summary: str, status: str, missed: list[str]) -> None:
        """Save how the run ended."""
        body = {"summary": summary, "status": status, "missed": missed}
        call("POST", f"/api/runs/{self.run_id}/finish", body)
        self.finished = True

    def list_claims(self) -> list[dict[str, Any]]:
        """List every claim with its state. The waiting ones are the queue."""
        claims = call("GET", "/api/claims")
        keep = ("claim_id", "claim_type", "amount_claimed", "summary", "state")
        return [{key: claim[key] for key in keep} for claim in claims]

    def update_todos(self, items: list[Todo]) -> str:
        """Replace the to-do list. Each item is a claim id and a status."""
        call("PUT", f"/api/runs/{self.run_id}/todos", {"items": items})
        return f"To-do list updated: {len(items)} items."

    def work_claim(self, claim_id: str) -> str:
        """Hand one waiting claim to a fresh helper and get back a one-line report."""
        if claim_id not in self.worked and len(self.worked) >= self.cap:
            return f"Refused: the cap of {self.cap} claims is reached."
        claim = call("GET", f"/api/claims/{claim_id}")
        if claim["state"] != "waiting":
            return f"Refused: {claim_id} is {claim['state']}, not waiting."
        self.worked.add(claim_id)
        failure = ""
        try:
            run(claim_id, f"claim-{claim_id}-{claim['attempts'] + 1}", self.llm)
        except Exception as error:
            failure = f"{type(error).__name__}: {error}"[:200]
        return self.report(claim_id, failure)

    def report(self, claim_id: str, failure: str) -> str:
        """Say in one line what happened to a claim."""
        claim = call("GET", f"/api/claims/{claim_id}")
        decision = claim["decision"]
        if decision:
            line = (
                f"{claim_id}: {decision['decision']}, payout ${decision['payout']:,.2f}"
            )
            return f"{line}, {claim['state'].replace('_', ' ')}."
        outcome = {
            "waiting": "back in the queue to be tried again",
            "needs_handler": "left for a handler",
        }.get(claim["state"], claim["state"])
        return f"{claim_id}: failed ({failure}). It is {outcome}."

    def finish_run(self, summary: str) -> str:
        """Finish the run with a short summary for the handlers."""
        missed = self.missed()
        if missed:
            ids = ", ".join(missed)
            return f"Refused: these waiting claims are inside the cap: {ids}."
        self.finish(summary, "complete", [])
        return "The run is finished."

    def tools(self) -> list[StructuredTool]:
        """Return the run agent's tools."""
        return [
            api_tool(function)
            for function in (
                self.list_claims,
                self.update_todos,
                self.work_claim,
                self.finish_run,
            )
        ]


def run_queue(run_id: int, cap: int, llm: BaseChatModel | None = None) -> None:
    """Run the agent on the queue, working at most cap claims, and save how it ended."""
    state = QueueRun(run_id, cap, llm or default_llm())
    limit = CALLS_PER_CLAIM * cap + 20
    try:
        instructions = call("GET", "/api/instructions")["run"]
        agent = create_agent(
            state.llm,
            tools=state.tools(),
            system_prompt=instructions,
            middleware=middleware(limit),
        )
        agent.invoke(
            {
                "messages": [
                    {
                        "role": "user",
                        "content": f"Work the queue. The cap is {cap} claims.",
                    }
                ]
            },
            config={
                "configurable": {"thread_id": f"run-{run_id}"},
                "recursion_limit": limit * 2 + 10,
            },
        )
    except Exception as error:
        state.finish(f"The run stopped early: {error}"[:300], "failed", state.missed())
        return
    if not state.finished:
        state.finish("The agent ended without a summary.", "incomplete", state.missed())
