"""Ads controller: pauses a product's ads in stores where it cannot be bought, and resumes them
when it is back. Runs every hour for open cases and for cases that recovered in the last day.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import psycopg
from psycopg.types.json import Jsonb

from agent.tools import Tools

ACTOR = "ads"
RESUME_AFTER_RECOVERY = timedelta(hours=24)


class AdsController:
    def __init__(self, conn: psycopg.Connection, run_id: int, tools: Tools):
        self.conn, self.run_id, self.tools = conn, run_id, tools

    def tick(self, now: datetime) -> dict:
        rows = self.conn.execute(
            """
            with scope as (
              select c.id as case_id, c.sku_id, c.status
              from cases c
              where c.run_id = %(run)s
                and (c.status in ('open', 'investigating', 'awaiting_approval', 'resolving')
                     or c.recovered_at >= %(since)s)
            ),
            affected as (
              select distinct s.case_id, s.sku_id, s.status, a.store_id
              from scope s join alerts a on a.case_id = s.case_id
            )
            select st.case_id, st.status, k.code as sku, x.code as store, h.available,
                   h.stock_units,
                   coalesce((select e.status = 'active' from ad_status_events e
                              where e.campaign_id = ac.id order by e.ts desc, e.id desc limit 1),
                            true) as active,
                   (select e.actor from ad_status_events e where e.campaign_id = ac.id
                     order by e.ts desc, e.id desc limit 1) as last_actor
            from affected st
            join skus k on k.id = st.sku_id
            join stores x on x.id = st.store_id
            join ad_campaigns ac on ac.store_id = st.store_id and ac.sku_id = st.sku_id
            left join store_hourly h on h.store_id = st.store_id and h.sku_id = st.sku_id
                                    and h.ts = %(last)s
            """,
            {
                "run": self.run_id,
                "since": now - RESUME_AFTER_RECOVERY,
                "last": now - timedelta(hours=1),
            },
        ).fetchall()
        pause: dict[tuple[int, str], list[str]] = {}
        resume: dict[tuple[int, str], list[str]] = {}
        for case_id, status, sku, store, available, stock, active, last_actor in rows:
            if available is None:
                continue
            if active and not available and status != "recovered":
                pause.setdefault((case_id, sku), []).append(store)
            elif not active and last_actor == ACTOR and available and stock > 0:
                resume.setdefault((case_id, sku), []).append(store)
        for (case_id, sku), stores in pause.items():
            self._act(now, case_id, "pause_ads", sku, stores, False)
        for (case_id, sku), stores in resume.items():
            self._act(now, case_id, "resume_ads", sku, stores, True)
        return {"paused": sum(map(len, pause.values())), "resumed": sum(map(len, resume.values()))}

    def _act(self, now, case_id, kind, sku, stores, active) -> None:
        verb = "Resume" if active else "Pause"
        rows = self.tools.set_ads(ACTOR, now, case_id, stores, [sku], active)
        self.conn.execute(
            "insert into actions (run_id, case_id, sim_ts, agent, kind, tier, status, title,"
            " params, executed_at, result) values (%s,%s,%s,%s,%s,'auto','executed',%s,%s,%s,%s)",
            (
                self.run_id, case_id, now, ACTOR, kind,
                f"{verb} ads in {len(stores)} store{'s' if len(stores) != 1 else ''}",
                Jsonb({"sku": sku, "stores": sorted(stores)}), now, Jsonb({"rows": rows}),
            ),
        )  # fmt: skip
