"""Orchestrator: owns the per-hour agent loop and hands work from one agent to the next.

    Monitor -> Investigator -> Resolver (+ Communicator, optimizer) -> Ads controller

Call `tick()` once after each simulated hour. Every agent writes to the audit log; the
orchestrator commits once per hour so the API sees a consistent picture.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

import psycopg

from agent import temporal_hooks, tracing
from agent.ads import AdsController
from agent.approvals import auto_approve
from agent.investigator import Investigator
from agent.learn import Learner
from agent.monitor import Monitor, TickResult
from agent.resolver import Resolver
from agent.tools import Tools


@dataclass
class HourReport:
    now: datetime
    monitor: TickResult
    findings: list[int] = field(default_factory=list)
    proposed: list[int] = field(default_factory=list)
    executed: list[int] = field(default_factory=list)
    approved: list[int] = field(default_factory=list)
    ads: dict = field(default_factory=dict)
    reports: list[int] = field(default_factory=list)


class Orchestrator:
    def __init__(
        self,
        conn: psycopg.Connection,
        run_id: int,
        tools: Tools,
        investigator: str = "auto",
        comms: str = "auto",
        auto_approve_after: float | None = None,
        approver: str = "simulated-ops-manager",
    ):
        self.conn, self.run_id = conn, run_id
        self.monitor = Monitor(conn, run_id)
        self.investigator = Investigator(conn, run_id, investigator)
        self.resolver = Resolver(conn, run_id, tools, comms)
        self.ads = AdsController(conn, run_id, tools)
        self.learner = Learner(conn, run_id)
        self.auto_approve_after, self.approver = auto_approve_after, approver

    def tick(self) -> HourReport:
        with tracing.observation("orchestrator.hour", run_id=self.run_id) as span:
            rep = self._hour()
            temporal_hooks.after_tick(self.conn, rep)  # no-op unless TEMPORAL_ADDRESS is set
            span.update(
                metadata={"sim_now": rep.now.isoformat()},
                output={
                    "opened": len(rep.monitor.opened),
                    "findings": len(rep.findings),
                    "proposed": len(rep.proposed),
                    "executed": len(rep.executed),
                    "approved": len(rep.approved),
                },
            )
            return rep

    def _hour(self) -> HourReport:
        m = self.monitor.tick()
        rep = HourReport(m.now, m)
        if self.auto_approve_after is not None:
            rep.approved = auto_approve(
                self.conn, self.run_id, m.now, self.auto_approve_after, self.approver
            )
        rep.findings = self.investigator.tick(m.now)
        r = self.resolver.tick(m.now)
        rep.proposed, rep.executed = r["planned"], r["executed"]
        rep.ads = self.ads.tick(m.now)
        rep.reports = self.learner.tick(m.now)  # weekly insights, as each week ends
        self.conn.commit()
        return rep
