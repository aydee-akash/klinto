"""Who responds to the stockouts in an eval run.

- klinto:     the full agent loop. A simulated ops manager approves each proposal after
              APPROVAL_DELAY_HOURS (one click, but not instantly).
- alert_only: what existing tools give a brand: an alert. A person reads it after
              ALERT_ONLY_DELAY_HOURS and applies the generic fix: an urgent shipment of one day
              of city sales from the Bengaluru DC, plus a short "please restock" email to the
              platform. Ads keep running.
- do_nothing: the Monitor raises alerts and nobody acts.

All three see the same customer demand for a given seed (the simulator keeps demand on its own
random stream), so the difference in lost sales is the effect of the response.

With two platforms, the alert-only person knows which app the alert came from: the shipment goes
to that platform's hub (one day of its sales) and the email to its account manager.
"""

from __future__ import annotations

from datetime import timedelta

import psycopg
from psycopg.types.json import Jsonb

from agent.monitor import Monitor
from agent.orchestrator import Orchestrator
from agent.tools import Tools
from sim.counterparts import Counterparts
from sim.world import World

POLICIES = ("klinto", "alert_only", "do_nothing")
APPROVAL_DELAY_HOURS = 1.0
ALERT_ONLY_DELAY_HOURS = 24
ALERT_ONLY_COVER_DAYS = 1.0


class AlertOnlyHuman:
    """Reads each new case a day late and does the generic thing."""

    def __init__(self, conn: psycopg.Connection, world: World, counterparts: Counterparts):
        self.conn, self.world, self.cp = conn, world, counterparts
        self.handled: set[int] = set()

    def tick(self, now) -> None:
        due = self.conn.execute(
            "select c.id, k.code, c.platform from cases c join skus k on k.id = c.sku_id"
            " where c.run_id = %s and c.opened_at <= %s",
            (self.world.run_id, now - timedelta(hours=ALERT_ONLY_DELAY_HOURS)),
        ).fetchall()
        for case_id, sku, platform in due:
            if case_id in self.handled:
                continue
            self.handled.add(case_id)
            k = self.world.sku_index[sku]
            plat = self.world.platform(platform if platform in self.world.platforms else None)
            qty = int(plat.city_daily[k] * ALERT_ONLY_COVER_DAYS)
            shipped = self.world.urgent_shipment(sku, qty, "brand", platform=plat.code)
            email = {
                "subject": f"Stockouts: {sku}",
                "body": "Hi, our product is out of stock in several of your stores. "
                "Please restock. Thanks.",
                "sku": sku,
                "platform": plat.code,
            }
            self.conn.execute(
                "insert into actions (run_id, case_id, sim_ts, agent, kind, tier, status, title,"
                " params, approved_by, approved_at, executed_at, result)"
                " values (%s,%s,%s,'human','urgent_shipment','needs_approval','executed',%s,%s,"
                " 'alert-only-human',%s,%s,%s)",
                (
                    self.world.run_id, case_id, now, "Generic urgent shipment",
                    Jsonb({"sku": sku, "lines": [{"source": "brand", "qty": qty}],
                           "platform": plat.code}), now, now,
                    Jsonb(shipped),
                ),
            )  # fmt: skip
            mail = self.conn.execute(
                "insert into actions (run_id, case_id, sim_ts, agent, kind, tier, status, title,"
                " params, approved_by, approved_at, executed_at)"
                " values (%s,%s,%s,'human','email_platform','needs_approval','executed',%s,%s,"
                " 'alert-only-human',%s,%s) returning id",
                (self.world.run_id, case_id, now, "Generic restock email", Jsonb(email), now, now),
            ).fetchone()[0]
            self.cp.receive_email(now, case_id, mail, "platform_am", email)


class Runner:
    """Steps one scenario under one policy, hour by hour."""

    def __init__(self, conn, world: World, policy: str, investigator: str, comms: str):
        self.conn, self.world, self.policy = conn, world, policy
        self.cp = Counterparts(conn, world)
        if policy == "klinto":
            tools = Tools(conn, world.run_id, world, self.cp)
            self.orch = Orchestrator(
                conn, world.run_id, tools, investigator, comms,
                auto_approve_after=APPROVAL_DELAY_HOURS,
            )  # fmt: skip
        else:
            self.monitor = Monitor(conn, world.run_id)
            self.human = AlertOnlyHuman(conn, world, self.cp) if policy == "alert_only" else None

    def step(self) -> None:
        self.world.step(1)
        self.cp.tick()
        if self.policy == "klinto":
            self.orch.tick()
            return
        r = self.monitor.tick()
        if self.human:
            self.human.tick(r.now)
        self.conn.commit()
