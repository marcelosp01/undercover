import os
import subprocess
import sys
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

from agent import claim, harness, models
from agent.stub import StubModel, tool_call
from agent.tests.conftest import Flaky


def get(backend, claim_id):
    return backend.get(f"/api/claims/{claim_id}").json()


def decision_args(decision, payout):
    return {
        "decision": decision,
        "payout": payout,
        "explanation": "Because.",
        "policy_section": "Policy wording section 9",
    }


class Scripted(StubModel):
    """Replies from a fixed script, and keeps every message it was shown."""

    script: list[AIMessage] = []
    seen: list[list[BaseMessage]] = []

    def claim_reply(self, messages):
        self.seen.append(list(messages))
        return self.script.pop(0)


def scripted(*replies):
    return Scripted(script=list(replies), seen=[])


def test_a_small_claim_is_approved_paid_and_logged(backend):
    assert claim.run("CLM-1001", StubModel()) == "Approved $420.00."
    done = get(backend, "CLM-1001")
    assert done["state"] == "decided"
    assert done["paid_amount"] == 420
    steps = [s["text"] for s in done["steps"]]
    assert "Read policy wording section 3" in steps
    assert "Read claims manual section 9" in steps
    assert "Recorded the decision: approve, payout $420.00" in steps
    kinds = {s["text"]: s["kind"] for s in done["steps"]}
    assert kinds["Read claims manual section 9"] == "read"


def test_an_over_limit_payment_is_refused_and_the_claim_awaits_sign_off(backend):
    big = next(
        c for c in backend.get("/api/claims").json() if c["amount_claimed"] > 1000
    )
    cid = big["claim_id"]
    llm = scripted(
        tool_call("record_decision", **decision_args("approve", 1250)),
        tool_call("pay_claim", amount=1250),
        AIMessage(content="Approved, waiting for sign-off."),
    )
    claim.run(cid, llm)
    final = get(backend, cid)
    assert final["state"] == "awaiting_sign_off"
    assert final["paid_amount"] is None
    shown = llm.seen[-1]
    refusal = [m for m in shown if isinstance(m, ToolMessage) and m.name == "pay_claim"]
    assert "409" in str(refusal[0].content)
    assert "sign-off" in str(refusal[0].content)


@pytest.mark.parametrize("decision", ["decline", "refer"])
def test_a_decline_or_referral_records_no_payment(backend, decision):
    llm = scripted(
        tool_call("record_decision", **decision_args(decision, 0)),
        AIMessage(content=f"{decision}."),
    )
    claim.run("CLM-1001", llm)
    final = get(backend, "CLM-1001")
    assert final["decision"]["decision"] == decision
    assert final["paid_amount"] is None
    assert final["state"] == "decided"


def test_a_claim_agent_can_only_act_on_its_own_claim(backend):
    other = {**decision_args("approve", 100), "claim_id": "CLM-1002"}
    llm = scripted(tool_call("record_decision", **other), AIMessage(content="Done."))
    claim.run("CLM-1001", llm)
    assert get(backend, "CLM-1001")["decision"]["payout"] == 100
    assert get(backend, "CLM-1002")["decision"] is None


def test_the_claim_agent_uses_the_instructions_from_the_backend(backend, monkeypatch):
    prompts = []
    real = claim.create_agent

    def spy(*args, **kwargs):
        prompts.append(kwargs["system_prompt"])
        return real(*args, **kwargs)

    monkeypatch.setattr(claim, "create_agent", spy)
    claim.run("CLM-1001", StubModel())
    assert prompts == [backend.get("/api/instructions").json()["claim"]]


def test_ending_without_a_decision_counts_as_a_failure(backend):
    with pytest.raises(RuntimeError, match="without recording a decision"):
        claim.run("CLM-1001", scripted(AIMessage(content="I give up.")))
    failed = get(backend, "CLM-1001")
    assert failed["state"] == "waiting"
    assert failed["attempts"] == 1
    assert "Attempt 1 failed" in failed["steps"][-1]["text"]


def test_a_timeout_is_retried_and_is_not_a_failed_claim(backend):
    llm = Flaky(failures={"CLM-1001": 1})
    claim.run("CLM-1001", llm)
    assert get(backend, "CLM-1001")["attempts"] == 0
    assert get(backend, "CLM-1001")["state"] == "decided"


def test_persistent_errors_fail_the_claim_and_raise(backend):
    llm = Flaky(failures={"CLM-1001": 99})
    with pytest.raises(TimeoutError):
        claim.run("CLM-1001", llm)
    assert get(backend, "CLM-1001")["state"] == "waiting"


def test_a_claim_that_is_not_waiting_is_not_touched(backend):
    claim.run("CLM-1001", StubModel())
    with pytest.raises(Exception, match="409"):
        claim.run("CLM-1001", StubModel())
    assert get(backend, "CLM-1001")["attempts"] == 0
    assert get(backend, "CLM-1001")["decision"]["payout"] == 420


def test_the_default_model_and_the_override(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    default = models.model()
    assert default.model_name == "deepseek/deepseek-v4.1-flash"
    assert default.reasoning_effort == "low"
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    override = models.model()
    assert override.model_name == "openrouter/free"
    assert override.reasoning_effort is None


def test_the_stub_flag_swaps_in_the_stub(monkeypatch):
    monkeypatch.setenv("UNDERCOVER_STUB", "1")
    assert isinstance(models.default_llm(), StubModel)


def test_describe_ignores_unknown_tools():
    assert harness.describe("nothing", {}) is None


def test_no_agent_code_reads_files():
    agent_dir = Path(__file__).resolve().parents[1]
    for path in agent_dir.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "open(" not in text, path
        assert "read_text" not in text, path
        assert "data/" not in text, path


def test_the_payout_tool_works_from_the_claims_own_policy(backend):
    lines = [
        {
            "description": "Cancelled hotel",
            "amount": 420,
            "quantity": 1,
            "kind": "expense",
            "nights": 0,
            "hours": 0,
        }
    ]
    llm = scripted(
        tool_call(
            "calculate_payout",
            benefit="trip_cancellation",
            lines=lines,
            paid_by_others=0,
        ),
        tool_call("record_decision", **decision_args("decline", 0)),
        AIMessage(content="Done."),
    )
    claim.run("CLM-1001", llm)
    result = next(m for m in llm.seen[-1] if isinstance(m, ToolMessage))
    assert '"needs_sign_off": false' in str(result.content)
    steps = [s["text"] for s in get(backend, "CLM-1001")["steps"]]
    assert "Worked out the payout" in steps


def test_importing_the_agent_does_not_load_the_env_file():
    env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    code = "import os, agent.main, backend.main; print(os.getenv('DATABASE_URL'))"
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "None"
