import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from agent import api, harness
from agent.stub import StubModel, tool_call
from backend.db import seed
from backend.main import app


@pytest.fixture(autouse=True)
def backend(tmp_path, monkeypatch):
    """Point the agent at an in-process backend with its own seeded database."""
    monkeypatch.setenv("UNDERCOVER_DB", str(tmp_path / "test.db"))
    for name in ("UNDERCOVER_STUB", "LANGFUSE_PUBLIC_KEY", "DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(harness, "RETRY_DELAY", 0)
    seed()
    client = TestClient(app)
    monkeypatch.setattr(api, "backend", lambda: client)
    return client


class Flaky(StubModel):
    """The stub, with model calls that fail on purpose.

    failures: how many model calls fail for a claim before it works.
    fail_after: fail only on the call that follows this tool's result.
    queue: a fixed script of tool calls for the run agent, as (name, args).
    """

    failures: dict[str, int] = {}
    fail_after: str = ""
    queue: tuple[tuple[str, dict], ...] = ()
    queue_error: bool = False

    def claim_reply(self, messages: list[BaseMessage]) -> AIMessage:
        first = next(m for m in messages if isinstance(m, HumanMessage))
        claim_id = str(first.content).split()[-1]
        last = messages[-1]
        name = last.name if isinstance(last, ToolMessage) else ""
        if self.failures.get(claim_id, 0) > 0 and self.fail_after in ("", name):
            self.failures[claim_id] -= 1
            raise TimeoutError("the provider timed out")
        return super().claim_reply(messages)

    def queue_reply(self, messages: list[BaseMessage]) -> AIMessage:
        if self.queue_error:
            raise TimeoutError("the provider timed out")
        if not self.queue:
            return super().queue_reply(messages)
        step = sum(isinstance(m, ToolMessage) for m in messages)
        if step >= len(self.queue):
            return AIMessage(content="Done.")
        name, args = self.queue[step]
        return tool_call(name, **args)
