"""Human approval of proposed actions. The approver must be a person, never an agent.

Approving only marks the actions; the Resolver carries them out on the next simulated hour,
in the same loop as everything else, so the world only ever changes between hours.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import psycopg
from psycopg.types.json import Jsonb

from agent import temporal_hooks
from agent.tools import check_approver


def _now(conn: psycopg.Connection, case_id: int) -> tuple[int, datetime]:
    row = conn.execute(
        "select c.run_id, r.sim_now from cases c join sim_runs r on r.id = c.run_id"
        " where c.id = %s",
        (case_id,),
    ).fetchone()
    if row is None:
        raise LookupError(f"no case {case_id}")
    return row


def decide(
    conn: psycopg.Connection,
    case_id: int,
    approver: str,
    approve: bool = True,
    action_ids: list[int] | None = None,
    edits: dict[int, dict] | None = None,
) -> list[int]:
    """Approve (or reject) the case's proposed actions that need approval. Returns their ids.

    edits: optional {action_id: {"lines": [...]}} to change an urgent shipment's quantities.
    """
    who = check_approver(approver)
    run_id, now = _now(conn, case_id)
    rows = conn.execute(
        """
        select id, kind, params from actions
        where case_id = %s and status = 'proposed' and tier = 'needs_approval'
          and (%s::bigint[] is null or id = any(%s))
        order by id for update
        """,
        (case_id, action_ids, action_ids),
    ).fetchall()
    ids = []
    for aid, kind, params in rows:
        change = (edits or {}).get(aid)
        if change and kind == "urgent_shipment" and approve:
            lines = [
                {"source": ln["source"], "qty": max(0, int(ln["qty"]))}
                for ln in change.get("lines", [])
                if ln.get("source") in ("brand", "brand_alt")
            ]
            if lines:
                params = {**params, "lines": lines, "edited_by": who}
        conn.execute(
            "update actions set status = %s, approved_by = %s, approved_at = %s, params = %s"
            " where id = %s",
            ("approved" if approve else "rejected", who, now, Jsonb(params), aid),
        )
        ids.append(aid)
    if ids:
        conn.execute(
            "insert into audit_log (run_id, sim_ts, actor, action, case_id, details)"
            " values (%s,%s,%s,%s,%s,%s)",
            (
                run_id,
                now,
                who,
                "action_approved" if approve else "action_rejected",
                case_id,
                Jsonb({"action_ids": ids, "edited": sorted(edits or {})}),
            ),
        )
        if not approve:
            left = conn.execute(
                "select 1 from actions where case_id = %s and status = 'proposed' limit 1",
                (case_id,),
            ).fetchone()
            if not left:
                conn.execute(
                    "update cases set status = 'resolving', updated_at = %s"
                    " where id = %s and status = 'awaiting_approval'",
                    (now, case_id),
                )
        # Tell the case's workflow (no-op unless TEMPORAL_ADDRESS is set; never raises).
        temporal_hooks.case_decided(case_id, who, approve, ids, now)
    return ids


def auto_approve(
    conn: psycopg.Connection, run_id: int, now: datetime, after_hours: float, approver: str
) -> list[int]:
    """For eval runs: a simulated person approves every proposal after a fixed delay."""
    cases = conn.execute(
        "select distinct case_id from actions where run_id = %s and status = 'proposed'"
        " and tier = 'needs_approval' and sim_ts <= %s",
        (run_id, now - timedelta(hours=after_hours)),
    ).fetchall()
    out = []
    for (case_id,) in cases:
        out += decide(conn, case_id, approver)
    return out
