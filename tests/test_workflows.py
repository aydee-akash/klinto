"""The optional Temporal layer: CaseWorkflow, its activities and the hooks.

Workflow tests run against a local Temporal dev server started from the `temporal` CLI already
on this machine (no download); they skip when the CLI is missing or the server will not start.
Timers here are real wall-clock seconds, so reminder and escalation tests use 1-2 s timers.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from temporalio import activity
from temporalio.client import WorkflowFailureError
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Replayer, Worker

from agent import temporal_hooks
from agent.approvals import decide
from agent.orchestrator import Orchestrator
from agent.tools import GuardrailError, Tools, check_approver
from agent.workflow_activities import CaseActivities
from agent.workflows import (
    CHECK_CASE,
    RECORD_NUDGE,
    ActionsExecuted,
    ActionsProposed,
    ActionState,
    CaseCheck,
    CaseStart,
    CaseView,
    CaseWorkflow,
    CheckRequest,
    Closed,
    Decision,
    FindingWritten,
    Nudge,
    Recovered,
    workflow_id,
)
from sim.counterparts import Counterparts
from sim.scenario import Injection, Scenario
from sim.world import World

FAKE_QUEUE = "klinto-test-fake"
TS = "2026-01-02T10:00:00+05:30"
TEMPORAL_ENV = (
    "TEMPORAL_ADDRESS",
    "TEMPORAL_NAMESPACE",
    "TEMPORAL_TASK_QUEUE",
    "KLINTO_APPROVAL_REMIND_SECONDS",
    "KLINTO_APPROVAL_ESCALATE_SECONDS",
    "KLINTO_CASE_MAX_OPEN_SECONDS",
)


# --------------------------------------------------------------------------- hooks, no server


@pytest.fixture
def fresh_hooks(monkeypatch):
    """No Temporal settings from the environment, and a hooks module with no client yet."""
    for name in TEMPORAL_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(temporal_hooks, "_bridge", None)
    return temporal_hooks


class Untouchable:
    """Stands in for a connection or report that a disabled hook must never look at."""

    def __getattr__(self, name):
        raise AssertionError(f"disabled hook touched .{name}")


def test_hooks_are_noops_without_temporal_address(fresh_hooks):
    assert fresh_hooks.settings() is None and not fresh_hooks.enabled()
    fresh_hooks.after_tick(Untouchable(), Untouchable())
    fresh_hooks.case_decided(1, "Asha", True, [1], datetime(2026, 1, 1))
    fresh_hooks.run_finished(Untouchable(), 1)
    assert fresh_hooks.case_view(1) is None
    assert fresh_hooks._bridge is None  # no thread, no client, no connection attempt


def test_settings_defaults(fresh_hooks, monkeypatch):
    monkeypatch.setenv("TEMPORAL_ADDRESS", "localhost:7233")
    monkeypatch.setenv("KLINTO_APPROVAL_REMIND_SECONDS", "not a number")
    cfg = fresh_hooks.settings()
    assert (cfg.namespace, cfg.task_queue) == ("default", "klinto-cases")
    assert (cfg.remind_after_s, cfg.escalate_after_s) == (1800.0, 7200.0)


def test_hooks_carry_on_when_the_server_is_down(fresh_hooks, monkeypatch, caplog):
    monkeypatch.setenv("TEMPORAL_ADDRESS", "127.0.0.1:1")  # nothing listens here
    with caplog.at_level(logging.WARNING, logger="klinto.temporal"):
        started = time.monotonic()
        fresh_hooks.case_decided(1, "Asha", True, [1], datetime(2026, 1, 1))
        fresh_hooks.case_decided(1, "Asha", True, [2], datetime(2026, 1, 1))  # cooling down
        assert fresh_hooks.case_view(1) is None
        assert time.monotonic() - started < fresh_hooks.CALL_TIMEOUT_S
    warnings = [r for r in caplog.records if "Temporal unavailable" in r.getMessage()]
    assert len(warnings) == 1  # one warning per outage, then skipped quietly


def test_approvals_and_the_loop_work_with_temporal_down(db, fresh_hooks, monkeypatch):
    monkeypatch.setenv("TEMPORAL_ADDRESS", "127.0.0.1:1")
    world, orch = _stalled_run(db)
    case_id = _waiting_case(db, world.run_id)
    assert decide(db, case_id, "Asha")
    db.commit()
    world.step(1)
    orch.tick()
    assert db.execute(
        "select count(*) from actions where case_id = %s and status = 'executed'"
        " and tier = 'needs_approval'",
        (case_id,),
    ).fetchone()[0]


def test_workflow_is_refused_as_an_approver():
    with pytest.raises(GuardrailError):
        check_approver("case_workflow")


# --------------------------------------------------------------------------- Temporal server


class Loop:
    """A background asyncio loop, so sync tests can drive the async SDK."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()

    def run(self, coro, timeout: float = 60):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def spawn(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def close(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)


# Fake activities for the workflow-only tests: answers per case, and every call recorded.
ANSWERS: dict[int, CaseCheck] = {}
CALLS: list[tuple[str, object]] = []


@activity.defn(name=CHECK_CASE)
async def fake_check(req: CheckRequest) -> CaseCheck:
    CALLS.append(("check", req))
    return ANSWERS.get(req.case_id, CaseCheck("investigating"))


@activity.defn(name=RECORD_NUDGE)
async def fake_nudge(n: Nudge) -> CaseCheck:
    CALLS.append((n.kind, n))
    ans = ANSWERS.get(n.case_id)
    if ans is None:
        actions = [ActionState(a, "proposed") for a in n.action_ids]
        return CaseCheck("awaiting_approval", actions, recorded=True)
    return ans


@pytest.fixture(scope="module")
def temporal():
    path = shutil.which("temporal") or "/opt/homebrew/bin/temporal"
    if not Path(path).exists():
        pytest.skip("Temporal CLI not installed")
    loop = Loop()
    try:
        env = loop.run(WorkflowEnvironment.start_local(dev_server_existing_path=path))
    except Exception as e:  # e.g. the port cannot be bound
        loop.close()
        pytest.skip(f"Temporal dev server did not start: {e}")

    async def make_worker():
        return Worker(
            env.client, task_queue=FAKE_QUEUE, workflows=[CaseWorkflow],
            activities=[fake_check, fake_nudge],
        )  # fmt: skip

    worker = loop.run(make_worker())
    running = loop.spawn(worker.run())
    yield SimpleNamespace(
        env=env, client=env.client, loop=loop,
        address=env.client.service_client.config.target_host,
    )  # fmt: skip
    loop.run(worker.shutdown())
    running.result(10)
    loop.run(env.shutdown())
    loop.close()


def _start(t, case_id: int, remind: float = 1000, escalate: float = 2000, max_open: float = 600):
    wid = f"test-{uuid.uuid4().hex[:8]}"
    start = CaseStart(case_id, 1, "TF-TEST", TS, False, remind, escalate, max_open)
    return t.loop.run(
        t.client.start_workflow(CaseWorkflow.run, start, id=wid, task_queue=FAKE_QUEUE)
    )


def _signal(t, handle, name: str, arg) -> None:
    t.loop.run(handle.signal(name, arg))


def _view(t, handle) -> CaseView:
    return t.loop.run(handle.query(CaseWorkflow.view))


def _until(t, handle, check, timeout: float = 10) -> CaseView:
    deadline = time.monotonic() + timeout
    while True:
        view = _view(t, handle)
        if check(view) or time.monotonic() > deadline:
            return view
        time.sleep(0.1)


def test_case_lifecycle_follows_the_signals(temporal):
    t = temporal
    h = _start(t, 101)
    assert t.loop.run(h.query(CaseWorkflow.current_stage)) == "opened"
    _signal(t, h, "finding_written", FindingWritten(5, "platform_not_moving", 0.8, "rules", TS))
    assert _until(t, h, lambda v: v.stage == "investigated").stage == "investigated"
    _signal(t, h, "actions_proposed", ActionsProposed([11, 12], ["email_platform"] * 2, TS))
    view = _until(t, h, lambda v: v.stage == "awaiting_approval")
    assert view.pending == [11, 12]
    _signal(t, h, "decided", Decision("Asha", True, [11, 12], TS))
    view = _until(t, h, lambda v: v.stage == "fix_running")
    assert (view.pending, view.approved, view.approvers) == ([], [11, 12], ["Asha"])
    _signal(t, h, "actions_executed", ActionsExecuted([11, 12], ["email_platform"] * 2, TS))
    _signal(t, h, "recovered", Recovered(TS))
    result: CaseView = t.loop.run(h.result())
    assert result.stage == "recovered"
    assert [s.stage for s in result.history] == [
        "opened", "investigated", "awaiting_approval", "fix_running", "recovered",
    ]  # fmt: skip
    assert result.reminders == 0 and not result.escalated
    # The same history replays deterministically.
    history = t.loop.run(h.fetch_history())
    t.loop.run(Replayer(workflows=[CaseWorkflow]).replay_workflow(history))


def test_waiting_approval_is_reminded_then_escalated(temporal):
    t = temporal
    CALLS.clear()
    h = _start(t, 102, remind=1, escalate=2)
    _signal(t, h, "actions_proposed", ActionsProposed([21], ["urgent_shipment"], TS))
    view = _until(t, h, lambda v: v.escalated, timeout=15)
    assert (view.reminders, view.escalated, view.stage) == (1, True, "awaiting_approval")
    kinds = [k for k, n in CALLS if isinstance(n, Nudge) and n.case_id == 102]
    assert kinds == ["reminder", "escalation"]
    # The workflow never decides: only a person's signal moves it on.
    _signal(t, h, "decided", Decision("Ravi", False, [21], TS))
    view = _until(t, h, lambda v: not v.pending)
    assert (view.rejected, view.approved, view.stage) == ([21], [], "opened")
    _signal(t, h, "closed", Closed("run finished", TS))
    result: CaseView = t.loop.run(h.result())
    assert (result.stage, result.closed_reason) == ("closed", "run finished")


def test_a_decision_whose_signal_was_lost_is_read_from_the_database(temporal):
    t = temporal
    ANSWERS[103] = CaseCheck("resolving", [ActionState(31, "approved", "Asha")], recorded=False)
    h = _start(t, 103, remind=1, escalate=2)
    _signal(t, h, "actions_proposed", ActionsProposed([31], ["email_platform"], TS))
    view = _until(t, h, lambda v: v.stage == "fix_running", timeout=10)
    assert (view.stage, view.approved, view.approvers) == ("fix_running", [31], ["Asha"])
    assert view.reminders == 0  # nothing was waiting any more, so nobody was reminded
    t.loop.run(h.signal("recovered", Recovered(TS)))
    assert t.loop.run(h.result()).stage == "recovered"


def test_a_decision_without_a_person_is_ignored(temporal):
    t = temporal
    h = _start(t, 104)
    _signal(t, h, "actions_proposed", ActionsProposed([41], ["email_platform"], TS))
    _signal(t, h, "decided", Decision("  ", True, [41], TS))
    view = _until(t, h, lambda v: v.stage == "awaiting_approval")
    assert (view.pending, view.approved) == ([41], [])
    t.loop.run(h.terminate("test over"))
    with pytest.raises(WorkflowFailureError):
        t.loop.run(h.result())


def test_a_case_open_too_long_is_checked_and_closed(temporal):
    t = temporal
    ANSWERS[105] = CaseCheck("investigating")
    h = _start(t, 105, max_open=1)
    result: CaseView = t.loop.run(h.result(), timeout=15)
    assert (result.stage, result.closed_reason) == ("closed", "expired")
    assert ("check", CheckRequest(105, [])) in CALLS


# --------------------------------------------------------------------------- end to end, real DB


STALLED = Injection(
    cause="platform_not_moving", variant="dispatch_stalled", skus=["TF-CHIPS-MASALA"],
    stores=["BLR-KOR", "BLR-IND", "BLR-HL"], day=2, hour=0, duration_hours=48,
)  # fmt: skip


def _stalled_run(db):
    """Three days with a stalled dispatch and nobody approving (as in test_agents)."""
    scenario = Scenario(name="t_flow", seed=5, days=3, injections=[STALLED])
    world = World(scenario, db)
    cp = Counterparts(db, world)
    tools = Tools(db, world.run_id, world, cp)
    orch = Orchestrator(db, world.run_id, tools, "rules", "template", auto_approve_after=None)
    for _ in range(scenario.hours):
        world.step(1)
        cp.tick()
        orch.tick()
    return world, orch


def _waiting_case(db, run_id: int) -> int:
    row = db.execute(
        "select case_id from actions where run_id = %s and status = 'proposed'"
        " and tier = 'needs_approval' order by id limit 1",
        (run_id,),
    ).fetchone()
    assert row, "the scenario should leave a proposal waiting for approval"
    return row[0]


def test_hourly_loop_and_approval_drive_real_case_workflows(db, temporal, fresh_hooks, monkeypatch):
    t = temporal
    queue = f"klinto-test-db-{uuid.uuid4().hex[:6]}"
    monkeypatch.setenv("TEMPORAL_ADDRESS", t.address)
    monkeypatch.setenv("TEMPORAL_TASK_QUEUE", queue)
    monkeypatch.setenv("KLINTO_APPROVAL_REMIND_SECONDS", "1")
    monkeypatch.setenv("KLINTO_APPROVAL_ESCALATE_SECONDS", "2")
    acts = CaseActivities(test_db=True)
    pool = ThreadPoolExecutor(max_workers=4)

    async def make_worker():
        return Worker(
            t.client, task_queue=queue, workflows=[CaseWorkflow],
            activities=[acts.check_case, acts.record_nudge], activity_executor=pool,
        )  # fmt: skip

    worker = t.loop.run(make_worker())
    running = t.loop.spawn(worker.run())
    try:
        world, orch = _stalled_run(db)
        case_id = _waiting_case(db, world.run_id)
        h = t.client.get_workflow_handle_for(CaseWorkflow.run, workflow_id(case_id))
        view = _until(t, h, lambda v: v.escalated, timeout=20)
        assert view.stage == "awaiting_approval" and view.cause == "platform_not_moving"
        assert view.reminders == 1 and view.escalated
        nudges = [
            r[0]
            for r in db.execute(
                "select action from audit_log where case_id = %s and actor = 'case_workflow'"
                " order by id",
                (case_id,),
            )
        ]
        assert nudges == ["approval_reminder", "approval_escalated"]
        # Still nothing approved: the workflow only reminds. A person approves through approvals.
        assert not db.execute(
            "select 1 from actions where case_id = %s and status = 'approved'", (case_id,)
        ).fetchone()
        assert decide(db, case_id, "Asha")
        db.commit()
        view = _until(t, h, lambda v: v.stage == "fix_running")
        assert view.approvers == ["Asha"] and not view.pending
        world.step(1)
        orch.tick()
        assert _until(t, h, lambda v: bool(v.executed)).executed
        temporal_hooks.run_finished(db, world.run_id)
        result: CaseView = t.loop.run(h.result(), timeout=15)
        assert result.stage in ("closed", "recovered")
        assert temporal_hooks.case_view(case_id)["stage"] == result.stage
    finally:
        t.loop.run(worker.shutdown())
        running.result(10)
        pool.shutdown()
