"""Temporal workflow that gives each case a durable lifecycle. Optional: off unless
TEMPORAL_ADDRESS is set (see agent/temporal_hooks.py for the hooks, agent/workflow_activities.py
for the activities and the worker).

One `CaseWorkflow` per case, workflow id `case-<case_id>`:

    opened -> investigated -> awaiting_approval -> fix_running -> recovered | closed

The hourly loop and the API send it signals (finding written, actions proposed, actions
executed, approved or rejected by a named person, recovered, closed). The workflow only records
them: it never approves anything and never acts on the world. What it adds is real (wall-clock)
time for a case that waits on people: if a proposal waits longer than `remind_after_s`, an
activity writes a reminder to the audit log; after `escalate_after_s` it writes an escalation.
Both activities re-read the actions from the database first, so a decision whose signal was lost
still counts. A case that stays open longer than `max_open_s` is checked once more and closed.

Workflow code must stay deterministic: no I/O, no clocks other than `workflow.now()`, and no
imports beyond the standard library and temporalio (activities are called by name).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

WORKFLOW_NAME = "CaseWorkflow"
CHECK_CASE = "klinto_check_case"
RECORD_NUDGE = "klinto_record_nudge"

STAGES = ("opened", "investigated", "awaiting_approval", "fix_running", "recovered", "closed")

ACTIVITY_TIMEOUT = timedelta(seconds=30)
ACTIVITY_RETRY = RetryPolicy(maximum_attempts=5, maximum_interval=timedelta(seconds=30))


def workflow_id(case_id: int) -> str:
    return f"case-{case_id}"


# --------------------------------------------------------------------------- inputs and signals


@dataclass
class CaseStart:
    case_id: int
    run_id: int
    sku: str
    opened_sim_ts: str
    reopened: bool = False
    remind_after_s: float = 1800.0  # wall-clock seconds a proposal may wait before a reminder
    escalate_after_s: float = 7200.0  # ... and before it is escalated
    max_open_s: float = 7 * 86400.0  # a case still open after this is checked and closed


@dataclass
class FindingWritten:
    finding_id: int
    cause: str
    confidence: float
    method: str
    sim_ts: str


@dataclass
class ActionsProposed:
    """The case's proposals now waiting for a person's approval (all of them, so proposals a
    newer finding superseded drop out)."""

    action_ids: list[int]
    kinds: list[str]
    sim_ts: str


@dataclass
class ActionsExecuted:
    action_ids: list[int]
    kinds: list[str]
    sim_ts: str


@dataclass
class Decision:
    """A person approved or rejected proposals (already recorded by agent/approvals.py)."""

    approver: str
    approved: bool
    action_ids: list[int]
    sim_ts: str


@dataclass
class Recovered:
    sim_ts: str


@dataclass
class Closed:
    reason: str
    sim_ts: str = ""


# --------------------------------------------------------------------------- activity payloads


@dataclass
class CheckRequest:
    case_id: int
    action_ids: list[int]


@dataclass
class ActionState:
    action_id: int
    status: str
    approved_by: str | None = None


@dataclass
class CaseCheck:
    case_status: str
    actions: list[ActionState] = field(default_factory=list)
    recorded: bool = False  # for nudges: whether an audit row was written


@dataclass
class Nudge:
    case_id: int
    kind: str  # "reminder" | "escalation"
    action_ids: list[int]
    waiting_s: float
    key: str  # makes the audit insert idempotent across activity retries


# --------------------------------------------------------------------------- query result


@dataclass
class StageChange:
    stage: str
    at: str  # workflow time (wall clock, deterministic)
    sim_ts: str


@dataclass
class CaseView:
    case_id: int
    stage: str
    cause: str | None
    confidence: float | None
    pending: list[int]
    approved: list[int]
    rejected: list[int]
    executed: list[int]
    approvers: list[str]
    reminders: int
    escalated: bool
    closed_reason: str | None
    history: list[StageChange]


@workflow.defn(name=WORKFLOW_NAME)
class CaseWorkflow:
    def __init__(self) -> None:
        self.case_id = 0
        self.stage = "opened"
        self.history: list[StageChange] = []
        self.cause: str | None = None
        self.confidence: float | None = None
        self.pending: list[int] = []
        self.approved: list[int] = []
        self.rejected: list[int] = []
        self.executed: list[int] = []
        self.approvers: list[str] = []
        self.reminders = 0
        self.escalated = False
        self.recovered = False
        self.closed_reason: str | None = None
        self.sim_ts = ""
        self.nudges = 0

    # ------------------------------------------------------------------ run

    @workflow.run
    async def run(self, start: CaseStart) -> CaseView:
        self.case_id = start.case_id
        self.sim_ts = self.sim_ts or start.opened_sim_ts
        self._refresh()
        deadline = workflow.now() + timedelta(seconds=start.max_open_s)
        while not self._done():
            left = (deadline - workflow.now()).total_seconds()
            if left <= 0:
                await self._expire()
                break
            if self.pending:
                await self._await_decision(start, left)
                continue
            if not await self._wait(lambda: self._done() or bool(self.pending), left):
                await self._expire()
        self._refresh()
        await workflow.wait_condition(workflow.all_handlers_finished)
        return self._view()

    async def _await_decision(self, start: CaseStart, left: float) -> None:
        """Wait for a person; remind, then escalate, on wall-clock timers."""

        def decided() -> bool:
            return self._done() or not self.pending

        remind = min(start.remind_after_s, left)
        if await self._wait(decided, remind) or remind == left:
            return
        await self._nudge("reminder", start.remind_after_s)
        if decided():
            return
        escalate = min(max(start.escalate_after_s - start.remind_after_s, 1.0), left - remind)
        if escalate <= 0 or await self._wait(decided, escalate):
            return
        await self._nudge("escalation", start.escalate_after_s)
        if not decided():
            await self._wait(decided, max(left - remind - escalate, 1.0))

    async def _nudge(self, kind: str, waiting_s: float) -> None:
        self.nudges += 1
        info = workflow.info()
        try:
            check: CaseCheck = await workflow.execute_activity(
                RECORD_NUDGE,
                Nudge(
                    self.case_id, kind, list(self.pending), waiting_s,
                    key=f"{info.workflow_id}/{info.run_id}/{self.nudges}",
                ),
                result_type=CaseCheck,
                start_to_close_timeout=ACTIVITY_TIMEOUT,
                retry_policy=ACTIVITY_RETRY,
            )  # fmt: skip
        except ActivityError as e:  # e.g. the database was down: keep waiting, don't fail
            workflow.logger.warning("case %s: %s not recorded (%s)", self.case_id, kind, e)
            return
        if check.recorded:
            if kind == "reminder":
                self.reminders += 1
            else:
                self.escalated = True
        self._sync(check)

    async def _expire(self) -> None:
        """The case outlived max_open_s: take the database's word for how it ended."""
        try:
            check: CaseCheck = await workflow.execute_activity(
                CHECK_CASE,
                CheckRequest(self.case_id, list(self.pending)),
                result_type=CaseCheck,
                start_to_close_timeout=ACTIVITY_TIMEOUT,
                retry_policy=ACTIVITY_RETRY,
            )
            self._sync(check)
        except ActivityError as e:
            workflow.logger.warning("case %s: final check failed (%s)", self.case_id, e)
        if not self._done():
            self.closed_reason = "expired"
        self._refresh()

    def _sync(self, check: CaseCheck) -> None:
        """Apply what the database says, in case a signal never arrived."""
        for a in check.actions:
            if a.action_id not in self.pending or a.status == "proposed":
                continue
            self.pending.remove(a.action_id)
            if a.status in ("approved", "executed"):
                self._add(self.approved, a.action_id)
                if a.approved_by:
                    self._add(self.approvers, a.approved_by)
            elif a.status == "rejected":
                self._add(self.rejected, a.action_id)
        if check.case_status == "recovered":
            self.recovered = True
        elif check.case_status == "closed" and not self.closed_reason:
            self.closed_reason = "closed"
        self._refresh()

    @staticmethod
    async def _wait(fn, seconds: float) -> bool:
        """True if fn() became true, False if the timer fired first."""
        try:
            await workflow.wait_condition(fn, timeout=timedelta(seconds=max(seconds, 1.0)))
            return True
        except TimeoutError:
            return False

    # ------------------------------------------------------------------ signals

    @workflow.signal(name="finding_written")
    def finding_written(self, s: FindingWritten) -> None:
        self.cause, self.confidence = s.cause, s.confidence
        self._refresh(s.sim_ts)

    @workflow.signal(name="actions_proposed")
    def actions_proposed(self, s: ActionsProposed) -> None:
        self.pending = [a for a in s.action_ids if a not in self.approved + self.rejected]
        self._refresh(s.sim_ts)

    @workflow.signal(name="actions_executed")
    def actions_executed(self, s: ActionsExecuted) -> None:
        for aid in s.action_ids:
            self._add(self.executed, aid)
            if aid in self.pending:  # executed means it was approved, even if we missed that
                self.pending.remove(aid)
                self._add(self.approved, aid)
        self._refresh(s.sim_ts)

    @workflow.signal(name="decided")
    def decided(self, s: Decision) -> None:
        if not s.approver.strip():  # approvals.py refuses this already; never trust an empty name
            workflow.logger.warning("ignored a decision without an approver on %s", self.case_id)
            return
        for aid in s.action_ids:
            if aid in self.pending:
                self.pending.remove(aid)
            self._add(self.approved if s.approved else self.rejected, aid)
        self._add(self.approvers, s.approver)
        self._refresh(s.sim_ts)

    @workflow.signal(name="recovered")
    def recovered_signal(self, s: Recovered) -> None:
        self.recovered = True
        self._refresh(s.sim_ts)

    @workflow.signal(name="closed")
    def closed(self, s: Closed) -> None:
        self.closed_reason = self.closed_reason or s.reason
        self._refresh(s.sim_ts)

    # ------------------------------------------------------------------ queries

    @workflow.query(name="stage")
    def current_stage(self) -> str:
        return self.stage

    @workflow.query(name="view")
    def view(self) -> CaseView:
        return self._view()

    # ------------------------------------------------------------------ state

    def _done(self) -> bool:
        return self.recovered or self.closed_reason is not None

    def _derive(self) -> str:
        if self.recovered:
            return "recovered"
        if self.closed_reason is not None:
            return "closed"
        if self.pending:
            return "awaiting_approval"
        if self.approved or self.executed:
            return "fix_running"
        if self.cause is not None:
            return "investigated"
        return "opened"

    def _refresh(self, sim_ts: str = "") -> None:
        self.sim_ts = sim_ts or self.sim_ts
        stage = self._derive()
        if not self.history or stage != self.stage:
            self.stage = stage
            self.history.append(StageChange(stage, workflow.now().isoformat(), self.sim_ts))

    @staticmethod
    def _add(items: list, value) -> None:
        if value not in items:
            items.append(value)

    def _view(self) -> CaseView:
        return CaseView(
            self.case_id, self.stage, self.cause, self.confidence, list(self.pending),
            list(self.approved), list(self.rejected), list(self.executed), list(self.approvers),
            self.reminders, self.escalated, self.closed_reason, list(self.history),
        )  # fmt: skip
