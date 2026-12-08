"""The claim agent: works one claim from a clean start."""

from langchain.agents import create_agent
from langchain_core.language_models import BaseChatModel

from agent.api import call
from agent.harness import StepLog, middleware, tracing
from agent.models import default_llm
from agent.tools import CLAIM_TOOLS, ClaimContext

CALL_LIMIT = 30


def run(claim_id: str, llm: BaseChatModel | None = None) -> str:
    """Work one claim and return the agent's final reply.

    A claim that fails before it has a decision goes back in the queue, or to a
    handler on the second failure, and the error is raised.
    """
    instructions = call("GET", "/api/instructions")["claim"]
    agent = create_agent(
        llm or default_llm(),
        tools=CLAIM_TOOLS,
        system_prompt=instructions,
        context_schema=ClaimContext,
        middleware=middleware(CALL_LIMIT),
    )
    thread_id = call("POST", f"/api/claims/{claim_id}/start")["thread_id"]
    try:
        with tracing(thread_id, StepLog(claim_id)) as config:
            result = agent.invoke(
                {"messages": [{"role": "user", "content": f"Claim {claim_id}"}]},
                context=ClaimContext(claim_id),
                config={**config, "recursion_limit": CALL_LIMIT * 2 + 10},
            )
        if call("GET", f"/api/claims/{claim_id}")["decision"] is None:
            raise RuntimeError("The agent finished without recording a decision")
    except Exception as error:
        reason = f"{type(error).__name__}: {error}"[:300]
        call("POST", f"/api/claims/{claim_id}/fail", {"reason": reason})
        raise
    return result["messages"][-1].text
