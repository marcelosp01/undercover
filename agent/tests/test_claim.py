import os
import subprocess
import sys
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig

from agent import harness, tools
from agent.stub import StubModel, tool_call
from agent.tests.conftest import (
    Flaky,
    decision_args,
    get,
    scripted,
    sign_off,
    steps,
)

LINE = {
    "description": "Cancelled hotel",
    "amount": 420,
    "quantity": 1,
    "kind": "expense",
    "nights": 0,
    "hours": 0,
}


def paused(backend, claim_id):
    config: RunnableConfig = {
        "configurable": {"thread_id": get(backend, claim_id)["thread_id"]}
    }
    return harness.claim_graph(StubModel()).get_state(config).next


def test_a_small_claim_is_approved_paid_once_and_logged(backend):
    line = harness.run_one("CLM-1001", StubModel())
    assert line == "CLM-1001: approve, payout $420.00, decided."
    done = get(backend, "CLM-1001")
    assert done["payment"]["amount"] == 420
    assert done["payment"]["signed_off_by"] is None
    log = steps(backend, "CLM-1001")
    assert "Read the claim" in log
    assert "Read policy wording section 3" in log
    assert "Read claims manual section 9" in log
    assert "Recorded the decision: approve, payout $420.00" in log
    assert log.count("Paid $420.00") == 1
    kinds = {s["text"]: s["kind"] for s in done["steps"]}
    assert kinds["Read claims manual section 9"] == "read"


def test_a_payout_over_the_limit_pauses_the_graph_unpaid(backend):
    harness.work_claim("CLM-1002", StubModel())
    held = get(backend, "CLM-1002")
    assert held["state"] == "awaiting_sign_off"
    assert held["payment"] is None
    assert paused(backend, "CLM-1002") == ("sign_off",)
    assert "Waiting for a handler to sign off" in steps(backend, "CLM-1002")


def test_after_a_sign_off_the_claim_is_picked_up_and_paid_once(backend):
    harness.work_claim("CLM-1002", StubModel())
    harness.carry_on("CLM-1002", StubModel())
    assert get(backend, "CLM-1002")["state"] == "awaiting_sign_off"

    sign_off(backend, "CLM-1002")
    harness.carry_on("CLM-1002", StubModel())
    harness.carry_on("CLM-1002", StubModel())

    done = get(backend, "CLM-1002")
    assert done["state"] == "decided"
    assert done["payment"]["signed_off_by"] == "HND-01"
    assert done["payment"]["signed_off_at"]
    log = steps(backend, "CLM-1002")
    assert log.count("Picked the claim back up after sign-off") == 1
    assert sum(step.startswith("Paid") for step in log) == 1
    assert log.count("Read the claim") == 1


def test_an_error_in_the_pay_step_keeps_the_decision_and_is_paid_next_time(
    backend, monkeypatch
):
    def broken(state, runtime):
        raise RuntimeError("the payment system is down")

    working = harness.pay_node
    monkeypatch.setattr(harness, "pay_node", broken)
    with pytest.raises(RuntimeError, match="payment system"):
        harness.work_claim("CLM-1001", StubModel())
    stuck = get(backend, "CLM-1001")
    assert (stuck["state"], stuck["attempts"]) == ("in_progress", 0)

    monkeypatch.setattr(harness, "pay_node", working)
    harness.carry_on("CLM-1001", StubModel())
    done = get(backend, "CLM-1001")
    assert done["state"] == "decided"
    assert done["thread_id"] == stuck["thread_id"]
    assert steps(backend, "CLM-1001").count("Read the claim") == 1


def test_an_error_before_the_decision_starts_afresh_on_a_new_thread(backend):
    with pytest.raises(TimeoutError):
        harness.work_claim("CLM-1001", Flaky(failures={"CLM-1001": 99}))
    failed = get(backend, "CLM-1001")
    assert (failed["state"], failed["attempts"]) == ("waiting", 1)

    harness.work_claim("CLM-1001", StubModel())
    done = get(backend, "CLM-1001")
    assert done["state"] == "decided"
    assert done["thread_id"] != failed["thread_id"]


@pytest.mark.parametrize("decision", ["decline", "refer"])
def test_a_decline_or_referral_records_no_payment(backend, decision):
    llm = scripted(
        tool_call("record_decision", **decision_args(decision, 0)),
        AIMessage(content=f"{decision}."),
    )
    harness.work_claim("CLM-1001", llm)
    final = get(backend, "CLM-1001")
    assert final["decision"]["decision"] == decision
    assert final["payment"] is None
    assert final["state"] == "decided"


def test_a_refusal_goes_back_to_the_model(backend):
    llm = scripted(
        tool_call("record_decision", **decision_args("approve", 100)),
        tool_call("record_decision", **decision_args("approve", 200)),
        AIMessage(content="Done."),
    )
    harness.work_claim("CLM-1001", llm)
    refusal = llm.seen[-1][-1]
    assert isinstance(refusal, ToolMessage)
    assert refusal.status == "error"
    assert "409" in str(refusal.content)
    assert get(backend, "CLM-1001")["payment"]["amount"] == 100


def test_a_claim_agent_can_only_act_on_its_own_claim(backend):
    other = {**decision_args("approve", 100), "claim_id": "CLM-1002"}
    llm = scripted(tool_call("record_decision", **other), AIMessage(content="Done."))
    harness.work_claim("CLM-1001", llm)
    assert get(backend, "CLM-1001")["decision"]["payout"] == 100
    assert get(backend, "CLM-1002")["decision"] is None


def test_the_claim_agent_uses_the_instructions_from_the_backend(backend):
    llm = scripted(
        tool_call("record_decision", **decision_args("decline", 0)),
        AIMessage(content="Done."),
    )
    harness.work_claim("CLM-1001", llm)
    system = llm.seen[0][0]
    assert isinstance(system, SystemMessage)
    assert system.content == backend.get("/api/instructions").json()["claim"]


def test_ending_without_a_decision_counts_as_a_failure(backend):
    with pytest.raises(RuntimeError, match="without recording a decision"):
        harness.work_claim("CLM-1001", scripted(AIMessage(content="I give up.")))
    failed = get(backend, "CLM-1001")
    assert (failed["state"], failed["attempts"]) == ("waiting", 1)
    assert "Attempt 1 failed" in failed["steps"][-1]["text"]


def test_the_model_call_limit_fails_the_claim(backend):
    looping = scripted(*[tool_call("list_wording_sections") for _ in range(40)])
    with pytest.raises(RuntimeError, match="30 model calls"):
        harness.work_claim("CLM-1001", looping)
    assert len(looping.seen) == 30
    assert get(backend, "CLM-1001")["state"] == "waiting"


def test_a_timeout_is_retried_and_is_not_a_failed_claim(backend):
    harness.work_claim("CLM-1001", Flaky(failures={"CLM-1001": 1}))
    assert get(backend, "CLM-1001")["attempts"] == 0
    assert get(backend, "CLM-1001")["state"] == "decided"


def test_a_claim_that_is_not_waiting_is_not_worked_again(backend):
    harness.work_claim("CLM-1001", StubModel())
    with pytest.raises(Exception, match="409"):
        harness.work_claim("CLM-1001", StubModel())
    assert harness.run_one("CLM-1001", StubModel()).endswith("decided.")
    assert get(backend, "CLM-1001")["attempts"] == 0


def test_the_payout_tool_works_from_the_claims_own_policy(backend):
    llm = scripted(
        tool_call(
            "calculate_payout",
            benefit="trip_cancellation",
            lines=[LINE],
            paid_by_others=0,
        ),
        tool_call("record_decision", **decision_args("decline", 0)),
        AIMessage(content="Done."),
    )
    harness.work_claim("CLM-1001", llm)
    result = next(m for m in llm.seen[-1] if isinstance(m, ToolMessage))
    assert '"needs_sign_off": false' in str(result.content)
    assert "Worked out the payout" in steps(backend, "CLM-1001")


def test_the_default_model_and_the_override(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("MODEL_NAME", raising=False)
    default = harness.model()
    assert default.model_name == "deepseek/deepseek-v4.1-flash"
    assert default.reasoning_effort == "low"
    monkeypatch.setenv("MODEL_NAME", "openrouter/free")
    override = harness.model()
    assert override.model_name == "openrouter/free"
    assert override.reasoning_effort is None


def test_the_stub_flag_swaps_in_the_stub(monkeypatch):
    monkeypatch.setenv("UNDERCOVER_STUB", "1")
    assert isinstance(harness.default_llm(), StubModel)


def test_describe_ignores_unknown_tools():
    assert tools.describe("nothing", {}) is None


def test_no_agent_code_reads_files():
    agent_dir = Path(__file__).resolve().parents[1]
    for path in agent_dir.glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "open(" not in text, path
        assert "read_text" not in text, path
        assert "data/" not in text, path


def test_importing_the_agent_does_not_load_the_env_file():
    env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    code = "import os, agent.__main__, backend.main; print(os.getenv('DATABASE_URL'))"
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "None"
