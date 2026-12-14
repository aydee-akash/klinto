"""Optional Temporal hooks: start and signal one CaseWorkflow per case (agent/workflows.py).

Off unless TEMPORAL_ADDRESS is set (e.g. localhost:7233); then also:
    TEMPORAL_NAMESPACE                 default "default"
    TEMPORAL_TASK_QUEUE                default "klinto-cases"
    KLINTO_APPROVAL_REMIND_SECONDS     wall-clock wait before a reminder (default 1800)
    KLINTO_APPROVAL_ESCALATE_SECONDS   wall-clock wait before an escalation (default 7200)
    KLINTO_CASE_MAX_OPEN_SECONDS       a case workflow still open after this closes (default 7 d)

Every hook is a no-op without TEMPORAL_ADDRESS and never raises: if the server is down, it logs
one warning, skips Temporal for COOLDOWN_S seconds and the hourly loop and the API carry on.
The workflow re-reads the database before it reminds anyone, and the first finding or proposal
for a case starts its workflow if the "opened" signal was lost, so a short outage heals itself.

The loop is synchronous and temporalio is asyncio, so the calls run on one background event loop
thread (one client per process), and each hook waits for its result with a timeout.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from dotenv import load_dotenv
from psycopg.pq import TransactionStatus
from temporalio.client import Client
from temporalio.common import WorkflowIDConflictPolicy
from temporalio.service import RPCError, RPCStatusCode

from agent.workflows import (
    WORKFLOW_NAME,
    ActionsExecuted,
    ActionsProposed,
    CaseStart,
    CaseView,
    Closed,
    Decision,
    FindingWritten,
    Recovered,
    workflow_id,
)

if TYPE_CHECKING:
    import psycopg

    from agent.orchestrator import HourReport

load_dotenv()
log = logging.getLogger("klinto.temporal")

CALL_TIMEOUT_S = 10.0  # the most one hook waits for Temporal
RPC_TIMEOUT = timedelta(seconds=5)
COOLDOWN_S = 30.0  # after a failure, skip Temporal this long instead of stalling every hour
UNREACHABLE = (RPCStatusCode.UNAVAILABLE, RPCStatusCode.DEADLINE_EXCEEDED)


@dataclass(frozen=True)
class Settings:
    address: str
    namespace: str
    task_queue: str
    remind_after_s: float
    escalate_after_s: float
    max_open_s: float


def _seconds(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    try:
        value = float(raw) if raw else default
    except ValueError:
        log.warning("%s=%r is not a number; using %s", name, raw, default)
        return default
    return value if value > 0 else default


def settings() -> Settings | None:
    """The Temporal settings, or None when TEMPORAL_ADDRESS is unset (Temporal is off)."""
    address = os.environ.get("TEMPORAL_ADDRESS", "").strip()
    if not address:
        return None
    return Settings(
        address=address,
        namespace=os.environ.get("TEMPORAL_NAMESPACE", "").strip() or "default",
        task_queue=os.environ.get("TEMPORAL_TASK_QUEUE", "").strip() or "klinto-cases",
        remind_after_s=_seconds("KLINTO_APPROVAL_REMIND_SECONDS", 1800.0),
        escalate_after_s=_seconds("KLINTO_APPROVAL_ESCALATE_SECONDS", 7200.0),
        max_open_s=_seconds("KLINTO_CASE_MAX_OPEN_SECONDS", 7 * 86400.0),
    )


def enabled() -> bool:
    return settings() is not None


# --------------------------------------------------------------------------- sync bridge


class _Bridge:
    """A background asyncio loop that owns the Temporal clients; callers block with a timeout."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(
            target=self.loop.run_forever, name="klinto-temporal", daemon=True
        )
        self.thread.start()
        self.clients: dict[tuple[str, str], Client] = {}
        self.lock = threading.Lock()  # one call at a time keeps each case's signals in order
        self.down_until = 0.0

    def call(self, cfg: Settings, fn: Callable[[Client], Awaitable[Any]]) -> Any:
        with self.lock:
            if time.monotonic() < self.down_until:
                log.debug("Temporal skipped (cooling down after a failure)")
                return None
            fut = asyncio.run_coroutine_threadsafe(self._call(cfg, fn), self.loop)
            try:
                return fut.result(CALL_TIMEOUT_S)
            except Exception as e:  # never let Temporal break the loop or the API
                fut.cancel()
                self.clients.pop((cfg.address, cfg.namespace), None)
                self.down_until = time.monotonic() + COOLDOWN_S
                log.warning(
                    "Temporal unavailable at %s (%s: %s); case workflows skipped for %.0f s",
                    cfg.address, type(e).__name__, e, COOLDOWN_S,
                )  # fmt: skip
                return None

    async def _call(self, cfg: Settings, fn: Callable[[Client], Awaitable[Any]]) -> Any:
        key = (cfg.address, cfg.namespace)
        client = self.clients.get(key)
        if client is None:
            client = await Client.connect(
                cfg.address, namespace=cfg.namespace, connect_timeout=RPC_TIMEOUT
            )
            self.clients[key] = client
        return await fn(client)


_bridge: _Bridge | None = None
_bridge_lock = threading.Lock()


def _get_bridge() -> _Bridge:
    global _bridge
    with _bridge_lock:
        if _bridge is None:
            _bridge = _Bridge()
        return _bridge


def _call(cfg: Settings, fn: Callable[[Client], Awaitable[Any]]) -> Any:
    try:
        return _get_bridge().call(cfg, fn)
    except Exception as e:  # belt and braces: e.g. the thread could not start
        log.warning("Temporal hook failed (%s: %s)", type(e).__name__, e)
        return None


# --------------------------------------------------------------------------- sending


@dataclass
class _Event:
    signal: str | None  # None: start the workflow (case opened or reopened)
    arg: Any = None
    start_if_missing: bool = False


async def _send_case(client: Client, cfg: Settings, start: CaseStart, events: list[_Event]):
    wid = workflow_id(start.case_id)
    for ev in events:
        if ev.signal is None:
            await client.start_workflow(
                WORKFLOW_NAME, start, id=wid, task_queue=cfg.task_queue,
                id_conflict_policy=WorkflowIDConflictPolicy.USE_EXISTING, rpc_timeout=RPC_TIMEOUT,
            )  # fmt: skip
        elif ev.start_if_missing:
            await client.start_workflow(
                WORKFLOW_NAME, start, id=wid, task_queue=cfg.task_queue,
                start_signal=ev.signal, start_signal_args=[ev.arg], rpc_timeout=RPC_TIMEOUT,
            )  # fmt: skip
        else:
            await _signal(client, wid, ev.signal, ev.arg)


async def _signal(client: Client, wid: str, name: str, arg: Any) -> None:
    try:
        await client.get_workflow_handle(wid).signal(name, arg, rpc_timeout=RPC_TIMEOUT)
    except RPCError as e:
        if e.status != RPCStatusCode.NOT_FOUND:  # not found: no workflow, or it already ended
            raise


async def _send_all(client: Client, cfg: Settings, plan: dict[int, tuple[CaseStart, list]]):
    results = await asyncio.gather(
        *(_send_case(client, cfg, start, events) for start, events in plan.values()),
        return_exceptions=True,
    )
    for case_id, res in zip(plan, results, strict=True):
        if not isinstance(res, BaseException):
            continue
        if isinstance(res, RPCError) and res.status in UNREACHABLE:
            raise res  # the server is gone: let the bridge back off
        log.warning("Temporal: case %s not updated (%s: %s)", case_id, type(res).__name__, res)


def _iso(ts: datetime | None) -> str:
    return ts.isoformat() if ts else ""


def _starts(conn: psycopg.Connection, cfg: Settings, case_ids: set[int]) -> dict[int, CaseStart]:
    rows = conn.execute(
        "select c.id, c.run_id, k.code, c.opened_at from cases c join skus k on k.id = c.sku_id"
        " where c.id = any(%s)",
        (sorted(case_ids),),
    ).fetchall()
    timers = (cfg.remind_after_s, cfg.escalate_after_s, cfg.max_open_s)
    return {
        cid: CaseStart(cid, run_id, sku, _iso(opened), False, *timers)
        for cid, run_id, sku, opened in rows
    }


def _plan(conn: psycopg.Connection, cfg: Settings, rep: HourReport) -> dict:
    """Read what this hour changed, as ordered signals per case."""
    now = _iso(rep.now)
    m = rep.monitor
    events: dict[int, list[_Event]] = defaultdict(list)
    reopened = set(m.reopened)
    for cid in [*m.opened, *m.reopened]:
        events[cid].append(_Event(None))
    if rep.findings:
        for cid, fid, cause, conf, method, ts in conn.execute(
            "select case_id, id, primary_cause, confidence, method, sim_ts from findings"
            " where id = any(%s) order by id",
            (rep.findings,),
        ):
            events[cid].append(
                _Event("finding_written", FindingWritten(fid, cause, conf, method, _iso(ts)), True)
            )
    touched = rep.proposed + rep.executed
    if touched:
        rows = conn.execute(
            "select case_id, id, kind, status from actions where id = any(%s) order by id",
            (touched,),
        ).fetchall()
        planned_cases = sorted({cid for cid, aid, _, _ in rows if aid in rep.proposed})
        waiting: dict[int, list[tuple[int, str]]] = defaultdict(list)
        if planned_cases:
            for cid, aid, kind in conn.execute(
                "select case_id, id, kind from actions where case_id = any(%s)"
                " and status = 'proposed' and tier = 'needs_approval' order by id",
                (planned_cases,),
            ):
                waiting[cid].append((aid, kind))
        for cid in planned_cases:
            w = waiting[cid]
            events[cid].append(
                _Event(
                    "actions_proposed",
                    ActionsProposed([a for a, _ in w], [k for _, k in w], now),
                    True,
                )
            )
        done: dict[int, list[tuple[int, str]]] = defaultdict(list)
        for cid, aid, kind, status in rows:
            if status == "executed":
                done[cid].append((aid, kind))
        for cid, d in done.items():
            arg = ActionsExecuted([a for a, _ in d], [k for _, k in d], now)
            events[cid].append(_Event("actions_executed", arg))
    for cid in m.recovered:
        events[cid].append(_Event("recovered", Recovered(now)))
    if not events:
        return {}
    starts = _starts(conn, cfg, set(events))
    for cid in reopened & set(starts):
        starts[cid].reopened = True
    return {cid: (starts[cid], evs) for cid, evs in events.items() if cid in starts}


# --------------------------------------------------------------------------- hooks


def after_tick(conn: psycopg.Connection, rep: HourReport) -> None:
    """Hourly loop: start workflows for new cases and signal findings, proposals and recoveries."""
    cfg = settings()
    if cfg is None:
        return
    idle = conn.info.transaction_status == TransactionStatus.IDLE
    try:
        plan = _plan(conn, cfg, rep)
    except Exception as e:
        log.warning("Temporal: could not read this hour's changes (%s: %s)", type(e).__name__, e)
        if idle:
            conn.rollback()
        return
    if idle:
        conn.commit()  # end the read-only transaction the queries above opened
    if plan:
        _call(cfg, lambda client: _send_all(client, cfg, plan))


def case_decided(
    case_id: int, approver: str, approved: bool, action_ids: list[int], sim_ts: datetime
) -> None:
    """After agent/approvals.py recorded a person's decision: tell the case's workflow."""
    cfg = settings()
    if cfg is None or not action_ids:
        return
    arg = Decision(approver, approved, list(action_ids), _iso(sim_ts))
    _call(cfg, lambda client: _signal(client, workflow_id(case_id), "decided", arg))


def run_finished(conn: psycopg.Connection, run_id: int) -> None:
    """The simulated run ended: close the workflows of cases that are still open."""
    cfg = settings()
    if cfg is None:
        return
    try:
        rows = conn.execute(
            "select c.id, r.sim_now from cases c join sim_runs r on r.id = c.run_id"
            " where c.run_id = %s and c.status not in ('recovered', 'closed')",
            (run_id,),
        ).fetchall()
    except Exception as e:
        log.warning("Temporal: could not list open cases (%s: %s)", type(e).__name__, e)
        return
    if not rows:
        return

    async def close_all(client: Client) -> None:
        for cid, now in rows:
            await _signal(client, workflow_id(cid), "closed", Closed("run finished", _iso(now)))

    _call(cfg, close_all)


def case_view(case_id: int) -> dict | None:
    """The case workflow's current state (stage, pending approvals, history), or None."""
    cfg = settings()
    if cfg is None:
        return None

    async def query(client: Client) -> CaseView | None:
        try:
            return await client.get_workflow_handle(workflow_id(case_id)).query(
                "view", result_type=CaseView, rpc_timeout=RPC_TIMEOUT
            )
        except RPCError as e:
            if e.status == RPCStatusCode.NOT_FOUND:
                return None
            raise

    view = _call(cfg, query)
    return asdict(view) if view else None
