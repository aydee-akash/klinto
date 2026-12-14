"""The tools agents act through, and the guardrails on them. Enforced here, in code.

- Each agent may call only the tools listed for it in ALLOWED (the Monitor and the Investigator
  may call none: they only read).
- Each action kind has a tier. 'auto' actions run at once (pause ads, reminders, tickets).
  'needs_approval' actions (they cost money or speak for the brand) run only once a human has
  approved them, and the approver can never be an agent.
- Every tool call is written to the audit log with the agent, the simulated time and the result.

The tools reach the outside world (the simulated brand ERP, platform, ads API and the
counterparts who read emails) through `World` and `Counterparts`; agents never touch them directly.

Tools that act on one platform (a shipment to its hub, its POs, its hub's QC) take `platform`;
None means the run's first platform, so single-platform callers need not name it. Emails and
tickets carry their platform in the message itself.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

import psycopg
from psycopg.types.json import Jsonb

if TYPE_CHECKING:
    from agent.email_relay import EmailRelay
    from sim.counterparts import Counterparts
    from sim.world import World

AGENTS = ("orchestrator", "monitor", "investigator", "resolver", "communicator", "ads")

ALLOWED: dict[str, frozenset[str]] = {
    "orchestrator": frozenset(),
    "monitor": frozenset(),
    "investigator": frozenset(),
    "resolver": frozenset({"urgent_shipment", "confirm_pos", "fix_quality"}),
    "communicator": frozenset({"send_email", "raise_ticket"}),
    "ads": frozenset({"set_ads"}),
}

TIER: dict[str, str] = {
    "pause_ads": "auto",
    "resume_ads": "auto",
    "raise_ticket": "auto",
    "chase_po": "auto",
    "flag_batch": "auto",
    "update_forecast": "auto",
    "urgent_shipment": "needs_approval",
    "email_platform": "needs_approval",
    "email_logistics": "needs_approval",
}

# Which agent carries out each kind of action.
OWNER: dict[str, str] = {
    "pause_ads": "ads",
    "resume_ads": "ads",
    "raise_ticket": "communicator",
    "chase_po": "resolver",
    "flag_batch": "resolver",
    "update_forecast": "resolver",
    "urgent_shipment": "resolver",
    "email_platform": "communicator",
    "email_logistics": "communicator",
}


class GuardrailError(Exception):
    """An agent tried something it is not allowed to do."""


def check_approver(approver: str | None) -> str:
    name = (approver or "").strip()
    if not name:
        raise GuardrailError("an approval needs the approver's name")
    if name.lower() in AGENTS or name.lower() in ("system", "agent", "klinto", "case_workflow"):
        raise GuardrailError(f"{name!r} is an agent; agents cannot approve actions")
    return name


class Tools:
    def __init__(
        self,
        conn: psycopg.Connection,
        run_id: int,
        world: World,
        counterparts: Counterparts | None = None,
        relay: EmailRelay | None = None,
    ):
        self.conn, self.run_id = conn, run_id
        self._world, self._counterparts = world, counterparts
        self._relay = relay  # optional real copy of sent emails (Resend); see email_relay.py

    def _gate(self, agent: str, tool: str) -> None:
        if tool not in ALLOWED.get(agent, frozenset()):
            raise GuardrailError(f"{agent} may not call {tool}")

    def _audit(self, now: datetime, agent: str, tool: str, case_id, details: dict) -> None:
        self.conn.execute(
            "insert into audit_log (run_id, sim_ts, actor, action, case_id, details)"
            " values (%s,%s,%s,%s,%s,%s)",
            (self.run_id, now, agent, "tool_call", case_id, Jsonb({"tool": tool, **details})),
        )

    # -------------------------------------------------------------- tools

    def set_ads(self, agent, now, case_id, store_codes, sku_codes, active: bool) -> list[int]:
        self._gate(agent, "set_ads")
        ids = self._world.set_ads(store_codes, sku_codes, active, agent)
        self._audit(
            now,
            agent,
            "set_ads",
            case_id,
            {"stores": list(store_codes), "skus": list(sku_codes), "active": active, "rows": ids},
        )
        return ids

    def urgent_shipment(
        self, agent, now, case_id, sku, lines: list[dict], fresh: bool, platform: str | None = None
    ) -> list:
        """Ship from the brand DCs to a platform's mother hub (the case's platform)."""
        self._gate(agent, "urgent_shipment")
        out = [
            self._world.urgent_shipment(sku, int(ln["qty"]), ln["source"], fresh, platform)
            for ln in lines
            if int(ln["qty"]) > 0
        ]
        self._audit(now, agent, "urgent_shipment", case_id,
                    {"sku": sku, "result": out, **_on(platform)})  # fmt: skip
        return out

    def confirm_pos(self, agent, now, case_id, sku, platform: str | None = None) -> int:
        """A reminder to the brand's own order desk to confirm this SKU's open POs from a
        platform."""
        self._gate(agent, "confirm_pos")
        n = self._world.confirm_pos(sku, platform)
        self._audit(now, agent, "confirm_pos", case_id,
                    {"sku": sku, "open_pos": n, **_on(platform)})  # fmt: skip
        return n

    def fix_quality(self, agent, now, case_id, sku, platform: str | None = None) -> None:
        """Flag the batch problem to the brand's warehouse, which fixes it for new batches to
        that platform's hub."""
        self._gate(agent, "fix_quality")
        self._world.fix_quality(sku, platform)
        self._audit(now, agent, "fix_quality", case_id, {"sku": sku, **_on(platform)})

    def send_email(self, agent, now, case_id, action_id, to: str, email: dict) -> int:
        self._gate(agent, "send_email")
        if self._counterparts is None:
            raise GuardrailError("no mail connection in this run")
        msg_id = self._counterparts.receive_email(now, case_id, action_id, to, email)
        self._audit(now, agent, "send_email", case_id, {"to": to, "message_id": msg_id})
        if self._relay is not None:
            self._relay_copy(now, agent, case_id, action_id, msg_id, to, email)
        return msg_id

    def _relay_copy(self, now, agent, case_id, action_id, msg_id, to, email) -> None:
        """Send the real copy through Resend. A failure is logged, never raised."""
        plat = email.get("platform")
        extra = {"platform": plat} if plat and plat != "swiftcart" else {}  # SwiftCart: as before
        res = self._relay.send(case_id, to, email["subject"], email["body"], **extra)
        if res.get("id"):
            self.conn.execute(
                "update messages set external_id = %s where id = %s", (res["id"], msg_id)
            )
        self.conn.execute(
            "insert into audit_log (run_id, sim_ts, actor, action, case_id, details)"
            " values (%s,%s,%s,%s,%s,%s)",
            (
                self.run_id,
                now,
                agent,
                "email_relayed" if res.get("id") else "email_relay_failed",
                case_id,
                Jsonb({"action_id": action_id, "message_id": msg_id, **res}),
            ),
        )

    def raise_ticket(self, agent, now, case_id, action_id, ticket: dict) -> int:
        self._gate(agent, "raise_ticket")
        if self._counterparts is None:
            raise GuardrailError("no platform ticket connection in this run")
        msg_id = self._counterparts.receive_ticket(now, case_id, action_id, ticket)
        self._audit(now, agent, "raise_ticket", case_id, {"message_id": msg_id})
        return msg_id


def _on(platform: str | None) -> dict:
    return {"platform": platform} if platform else {}
