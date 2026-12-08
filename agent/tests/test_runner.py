import json
from typing import ClassVar

import pytest
from langchain_core.messages import BaseMessage, ToolMessage
from langchain_core.runnables import RunnableConfig

from agent import __main__ as cli
from agent import harness
from agent.harness import run_queue
from agent.stub import StubModel
from agent.tests.conftest import Flaky, get, sign_off


def new_run(backend, cap):
    return backend.post("/api/runs", json={"cap": cap}).json()["id"]


def states(backend):
    claims = backend.get("/api/claims").json()
    return {c["claim_id"]: c["state"] for c in claims}


def latest(backend):
    return backend.get("/api/runs/latest").json()


def call_tool(name, **args):
    return (name, args)


def test_a_capped_run_works_exactly_the_cap_and_leaves_the_rest_waiting(backend):
    run_queue(new_run(backend, 5), StubModel())
    counts = {}
    for state in states(backend).values():
        counts[state] = counts.get(state, 0) + 1
    assert counts.get("waiting") == 20
    assert counts.get("decided", 0) + counts.get("awaiting_sign_off", 0) == 5
    run = latest(backend)
    assert run["status"] == "complete"
    assert run["summary"] == "Worked 5 claims."


def test_the_to_do_list_is_stored_with_every_item_ticked_off(backend):
    run_queue(new_run(backend, 3), StubModel())
    todos = latest(backend)["todos"]
    assert [t["text"] for t in todos] == ["CLM-1001", "CLM-1002", "CLM-1003"]
    assert {t["status"] for t in todos} == {"done"}


class Recording(StubModel):
    """The stub, keeping what the run agent was shown."""

    shown: ClassVar[list[list[BaseMessage]]] = []

    def queue_reply(self, messages):
        self.shown.append(list(messages))
        return super().queue_reply(messages)


def test_the_run_agent_sees_only_one_line_reports(backend):
    Recording.shown.clear()
    run_queue(new_run(backend, 3), Recording())
    last = Recording.shown[-1]
    reports = [m for m in last if isinstance(m, ToolMessage) and m.name == "work_claim"]
    assert len(reports) == 3
    assert all(len(str(m.content)) < 120 for m in reports)
    everything = json.dumps([str(m.content) for m in last])
    assert "story" not in everything
    assert "documents" not in everything


def test_a_failed_claim_does_not_stop_the_run(backend):
    run_queue(new_run(backend, 3), Flaky(failures={"CLM-1002": 99}))
    final = states(backend)
    assert final["CLM-1001"] == "decided"
    assert final["CLM-1002"] == "waiting"
    assert final["CLM-1003"] == "awaiting_sign_off"
    assert backend.get("/api/claims/CLM-1002").json()["attempts"] == 1
    assert latest(backend)["status"] == "complete"


def test_a_failed_claim_is_tried_again_and_succeeds(backend):
    script = (
        call_tool("list_waiting_claims"),
        call_tool("work_claim", claim_id="CLM-1001"),
        call_tool("work_claim", claim_id="CLM-1001"),
        call_tool("finish_run", summary="Done."),
    )
    llm = Flaky(failures={"CLM-1001": 3}, queue=script)
    run_queue(new_run(backend, 1), llm)
    claim = backend.get("/api/claims/CLM-1001").json()
    assert claim["state"] == "decided"
    assert claim["attempts"] == 1
    assert latest(backend)["status"] == "complete"


def test_a_claim_that_fails_twice_is_left_for_a_handler(backend):
    script = (
        call_tool("list_waiting_claims"),
        call_tool("work_claim", claim_id="CLM-1001"),
        call_tool("work_claim", claim_id="CLM-1001"),
        call_tool("work_claim", claim_id="CLM-1001"),
        call_tool("finish_run", summary="One claim needs a handler."),
    )
    llm = Flaky(failures={"CLM-1001": 99}, queue=script)
    run_queue(new_run(backend, 1), llm)
    assert states(backend)["CLM-1001"] == "needs_handler"
    assert backend.get("/api/claims/CLM-1001").json()["attempts"] == 2
    assert latest(backend)["status"] == "complete"


def test_a_claim_that_fails_after_deciding_is_never_decided_or_paid_twice(backend):
    script = (
        call_tool("list_waiting_claims"),
        call_tool("work_claim", claim_id="CLM-1001"),
        call_tool("work_claim", claim_id="CLM-1001"),
        call_tool("finish_run", summary="Done."),
    )
    llm = Flaky(failures={"CLM-1001": 99}, fail_after="record_decision", queue=script)
    run_queue(new_run(backend, 1), llm)
    claim = backend.get("/api/claims/CLM-1001").json()
    assert claim["decision"]["payout"] == 420
    assert claim["attempts"] == 0
    assert claim["payment"] is None
    decisions = [s for s in claim["steps"] if s["text"].startswith("Recorded")]
    assert len(decisions) == 1


def refusals(llm):
    last = llm.shown[-1]
    return [str(m.content) for m in last if getattr(m, "status", "") == "error"]


class Recorded(Flaky):
    """A scripted queue agent that keeps what it was shown."""

    shown: ClassVar[list[list[BaseMessage]]] = []

    def queue_reply(self, messages):
        self.shown.append(list(messages))
        return super().queue_reply(messages)


def test_work_claim_refuses_past_the_cap_and_for_claims_not_waiting(backend):
    script = (
        call_tool("work_claim", claim_id="CLM-1001"),
        call_tool("work_claim", claim_id="CLM-1002"),
        call_tool("work_claim", claim_id="CLM-1001"),
        call_tool("finish_run", summary="Done."),
    )
    Recorded.shown.clear()
    run_queue(new_run(backend, 1), Recorded(queue=script))
    assert refusals(Recorded(queue=script)) == [
        "409: The cap of 1 claims is reached",
        "Refused: CLM-1001 is decided, not waiting.",
    ]


def test_finish_run_refuses_while_waiting_claims_remain_inside_the_cap(backend):
    script = (
        call_tool("work_claim", claim_id="CLM-1001"),
        call_tool("finish_run", summary="Done."),
        call_tool("work_claim", claim_id="CLM-1002"),
        call_tool("finish_run", summary="Done."),
    )
    Recorded.shown.clear()
    run_queue(new_run(backend, 2), Recorded(queue=script))
    (refusal,) = refusals(Recorded(queue=script))
    assert refusal.startswith("409: These waiting claims are inside the cap: CLM-1002")
    assert latest(backend)["status"] == "complete"


def test_an_over_limit_claim_pauses_on_its_own_thread_and_the_run_goes_on(backend):
    run_queue(new_run(backend, 3), StubModel())
    assert latest(backend)["status"] == "complete"
    assert states(backend)["CLM-1002"] == "awaiting_sign_off"
    config: RunnableConfig = {
        "configurable": {"thread_id": get(backend, "CLM-1002")["thread_id"]}
    }
    assert harness.claim_graph(StubModel()).get_state(config).next == ("sign_off",)

    sign_off(backend, "CLM-1002")
    harness.carry_on("CLM-1002", StubModel())
    assert states(backend)["CLM-1002"] == "decided"


def test_a_run_that_ends_without_a_summary_is_incomplete_with_the_missed_claims(
    backend,
):
    run_queue(new_run(backend, 5), Flaky(queue=(call_tool("list_waiting_claims"),)))
    run = latest(backend)
    assert run["status"] == "incomplete"
    assert len(run["missed"]) == 25


def test_a_run_whose_agent_breaks_is_marked_failed(backend):
    run_queue(new_run(backend, 5), Flaky(queue_error=True))
    run = latest(backend)
    assert run["status"] == "failed"
    assert "timed out" in run["summary"]
    assert len(run["missed"]) == 25


def test_the_run_agent_uses_the_run_instructions(backend, monkeypatch):
    prompts = []
    real = harness.create_agent

    def spy(*args, **kwargs):
        prompts.append(kwargs["system_prompt"])
        return real(*args, **kwargs)

    monkeypatch.setattr(harness, "create_agent", spy)
    run_queue(new_run(backend, 1), StubModel())
    assert prompts == [backend.get("/api/instructions").json()["run"]]


def test_the_command_line_works_one_claim_or_the_queue(backend, monkeypatch, capsys):
    monkeypatch.setenv("UNDERCOVER_STUB", "1")
    cli.main(["CLM-1001"])
    assert capsys.readouterr().out.strip() == (
        "CLM-1001: approve, payout $420.00, decided."
    )
    cli.main(["--max-claims", "2"])
    assert capsys.readouterr().out.startswith("Run 1 complete: Worked 2 claims.")
    assert states(backend)["CLM-1002"] == "awaiting_sign_off"


class Stopping(StubModel):
    """The stub, stopped as by Ctrl-C when it reaches a claim's third step."""

    claim: str = ""

    def claim_reply(self, messages):
        asked = str(messages[1].content)
        done = sum(isinstance(m, ToolMessage) for m in messages)
        if asked.endswith(self.claim) and done == 2:
            raise KeyboardInterrupt
        return super().claim_reply(messages)


def test_a_claim_stopped_partway_carries_on_from_its_last_step(backend):
    with pytest.raises(KeyboardInterrupt):
        harness.work_claim("CLM-1001", Stopping(claim="CLM-1001"))
    stopped = get(backend, "CLM-1001")
    assert (stopped["state"], stopped["attempts"]) == ("in_progress", 0)

    harness.carry_on("CLM-1001", StubModel())

    done = get(backend, "CLM-1001")
    assert done["state"] == "decided"
    assert done["thread_id"] == stopped["thread_id"]
    assert done["attempts"] == 0
    log = [step["text"] for step in done["steps"]]
    assert log.count("Read the claim") == 1
    assert log.count("Read policy wording section 3") == 1
    assert sum(text.startswith("Recorded the decision") for text in log) == 1


def test_a_stopped_run_is_finished_by_the_next_one_within_its_cap(backend):
    run_id = new_run(backend, 3)
    with pytest.raises(KeyboardInterrupt):
        run_queue(run_id, Stopping(claim="CLM-1002"))
    assert latest(backend)["status"] == "running"
    assert states(backend)["CLM-1002"] == "in_progress"

    assert new_run(backend, 10) == run_id
    run_queue(run_id, StubModel())

    run = latest(backend)
    assert run["status"] == "complete"
    assert run["claims"] == ["CLM-1001", "CLM-1002", "CLM-1003"]
    assert states(backend)["CLM-1002"] == "awaiting_sign_off"
    assert list(states(backend).values()).count("waiting") == 22


def test_a_run_first_pays_what_was_signed_off_while_the_agent_was_away(backend):
    harness.work_claim("CLM-1002", StubModel())
    sign_off(backend, "CLM-1002")
    run_queue(new_run(backend, 1), StubModel())
    assert states(backend)["CLM-1002"] == "decided"
    assert latest(backend)["claims"] == ["CLM-1001"]


def test_a_claim_that_cannot_be_carried_on_does_not_stop_the_run(backend):
    backend.post("/api/claims/CLM-1005/start")
    run_queue(new_run(backend, 1), Flaky(failures={"CLM-1005": 99}))
    assert latest(backend)["status"] == "complete"
    assert get(backend, "CLM-1005")["attempts"] == 1


def test_a_resumed_run_is_told_how_its_claims_stand(backend):
    run_id = new_run(backend, 3)
    with pytest.raises(KeyboardInterrupt):
        run_queue(run_id, Stopping(claim="CLM-1002"))
    harness.carry_on("CLM-1002", StubModel())
    task = harness.run_task(run_id)
    assert "CLM-1001: approve, payout $420.00, decided." in task
    assert "CLM-1002: approve" in task
    assert "awaiting sign off" in task
