"""Activities for CaseWorkflow (the database work) and the Temporal worker.

uv run python -m agent worker            # app database
uv run python -m agent worker --test-db  # TEST_DATABASE_URL, for `agent watch --test-db`

The activities read actions and cases and write reminders and escalations to the audit log.
They never approve, reject or execute anything: approval goes only through agent/approvals.py,
with a person's name.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from concurrent.futures import ThreadPoolExecutor

from psycopg.types.json import Jsonb
from temporalio import activity
from temporalio.client import Client
from temporalio.worker import Worker

from agent.temporal_hooks import settings
from agent.workflows import (
    CHECK_CASE,
    RECORD_NUDGE,
    ActionState,
    CaseCheck,
    CaseWorkflow,
    CheckRequest,
    Nudge,
)
from db.connection import connect

ACTOR = "case_workflow"
NUDGE_ACTION = {"reminder": "approval_reminder", "escalation": "approval_escalated"}

log = logging.getLogger("klinto.temporal")


def _check(conn, case_id: int, action_ids: list[int]) -> CaseCheck:
    row = conn.execute("select status from cases where id = %s", (case_id,)).fetchone()
    if row is None:  # the run was deleted (e.g. a test database was wiped)
        return CaseCheck("closed")
    rows = conn.execute(
        "select id, status, approved_by from actions where case_id = %s and id = any(%s)"
        " order by id",
        (case_id, action_ids),
    ).fetchall()
    return CaseCheck(row[0], [ActionState(*r) for r in rows])


class CaseActivities:
    def __init__(self, test_db: bool = False):
        self.test_db = test_db

    @activity.defn(name=CHECK_CASE)
    def check_case(self, req: CheckRequest) -> CaseCheck:
        with connect(test=self.test_db) as conn:
            return _check(conn, req.case_id, req.action_ids)

    @activity.defn(name=RECORD_NUDGE)
    def record_nudge(self, n: Nudge) -> CaseCheck:
        """Write a reminder or escalation to the audit log if proposals are still waiting."""
        with connect(test=self.test_db) as conn:
            check = _check(conn, n.case_id, n.action_ids)
            waiting = [a.action_id for a in check.actions if a.status == "proposed"]
            if not waiting or check.case_status in ("recovered", "closed"):
                return check
            row = conn.execute(
                """
                insert into audit_log (run_id, sim_ts, actor, action, case_id, details)
                select c.run_id, r.sim_now, %s, %s, c.id, %s
                from cases c join sim_runs r on r.id = c.run_id
                where c.id = %s and not exists (
                    select 1 from audit_log
                    where case_id = %s and actor = %s and details ->> 'key' = %s
                )
                returning id
                """,
                (
                    ACTOR,
                    NUDGE_ACTION[n.kind],
                    Jsonb(
                        {
                            "key": n.key,
                            "action_ids": waiting,
                            "waiting_minutes": round(n.waiting_s / 60, 1),
                        }
                    ),
                    n.case_id,
                    n.case_id,
                    ACTOR,
                    n.key,
                ),
            ).fetchone()
            conn.commit()
            check.recorded = True  # written now, or by an earlier attempt of this activity
            if row:
                log.info("case %s: %s for actions %s", n.case_id, n.kind, waiting)
            return check


async def run_worker(test_db: bool = False) -> None:
    cfg = settings()
    if cfg is None:
        raise SystemExit("TEMPORAL_ADDRESS is not set (e.g. TEMPORAL_ADDRESS=localhost:7233).")
    client = await Client.connect(cfg.address, namespace=cfg.namespace)
    acts = CaseActivities(test_db)
    with ThreadPoolExecutor(max_workers=8) as pool:
        worker = Worker(
            client,
            task_queue=cfg.task_queue,
            workflows=[CaseWorkflow],
            activities=[acts.check_case, acts.record_nudge],
            activity_executor=pool,
        )
        db = "test database" if test_db else "app database"
        print(
            f"Worker on {cfg.address} ({cfg.namespace}), queue {cfg.task_queue}, {db}.", flush=True
        )
        await worker.run()


def main(test_db: bool = False) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(run_worker(test_db))
