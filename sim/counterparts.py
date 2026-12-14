"""The people at the other end of Klinto's emails and tickets, simulated.

- The platform account manager reads emails about reorder levels, stalled dispatches and extra
  refill runs.
- Platform support handles listing tickets.
- The logistics partner reads emails about missed delivery slots.

Each has hidden rules that the agent is never told. Its decision comes from code, so eval runs
are repeatable:

- It acts only on a specific request with evidence attached. A vague "please restock" earns a
  reply asking for data and nothing changes.
- It checks the request against the real state of its own systems. Asking the platform to fix
  something that is not broken gets a polite no (a wrong action costs a round trip).
- Each takes time to reply, and fixes land later still (a reorder change waits for the next
  refill cycle).

The reply text comes from a template, or from Claude Haiku 5.5 writing in the persona's voice
when `llm=True` and a key is set. Either way the decision itself is made by the code here.

Platforms: each platform has its own account manager and support desk, with their own hidden
rules; an email or ticket carries its platform (SwiftCart's when it names none) and they act
only on their own stores. Minuto's account manager (Arjun) is slower than SwiftCart's (Priya)
and more demanding: before raising reorder levels or resuming dispatch he wants the reorder
or transfer rows *and* recent store sales rows; for an extra refill run, sales *and* forecast
rows; and Minuto sends at most one extra run per product a day. Minuto support is slower too.
The logistics partner is the brand's, shared: it fixes slots at whichever hub the email names.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field

import psycopg

from agent import tracing
from sim import config as C
from sim.world import LISTED, World

REPLY_HOURS = {"platform_am": 2, "logistics": 2, "support": 1}  # SwiftCart's people
TICKET_FIX_HOURS = {"listing": 6, "phantom": 4}
EXTRA_RUN_GAP_HOURS = 12  # the platform sends at most one extra run per product in this time
PERSONA_MODEL = "claude-haiku-5-5"

# Per platform: reply hours, ticket fix hours, extra-run gap, and the rows the account manager
# needs before acting, per request (every table in one of the sets must be attached).
PLATFORM_RULES = {
    "swiftcart": {
        "reply_hours": {"platform_am": 2, "support": 1},
        "ticket_fix_hours": TICKET_FIX_HOURS,
        "extra_run_gap_hours": EXTRA_RUN_GAP_HOURS,
        "needs": {
            "raise_reorder_levels": [{"reorder_levels"}],
            "resume_dispatch": [{"platform_transfers"}],
            "extra_refill": [{"store_hourly"}, {"forecasts"}],  # either will do
        },
    },
    "minuto": {
        "reply_hours": {"platform_am": 4, "support": 3},
        "ticket_fix_hours": {"listing": 8, "phantom": 6},
        "extra_run_gap_hours": 24,
        "needs": {
            "raise_reorder_levels": [{"reorder_levels", "store_hourly"}],
            "resume_dispatch": [{"platform_transfers", "store_hourly"}],
            "extra_refill": [{"store_hourly", "forecasts"}],
        },
    },
}
NEEDS_MORE = {
    "swiftcart": {
        "raise_reorder_levels": "Please send the store-level reorder data.",
        "resume_dispatch": "Which stores and which refills? Please share the data.",
        "extra_refill": "Can you show us the sales against forecast?",
    },
    "minuto": {
        "raise_reorder_levels": "Before we change reorder levels we need both the store reorder"
        " settings and the recent sales for those stores. Please send both.",
        "resume_dispatch": "Please send the refill records and the recent sales for those stores"
        " so we can check the dispatch.",
        "extra_refill": "We need the store sales and your forecast for the same hours before we"
        " add a run.",
    },
}

PERSONAS = {
    "platform_am": (
        "Priya, key account manager at SwiftCart, the quick commerce platform. Busy, friendly, "
        "precise. Signs off as Priya, SwiftCart Brand Partnerships."
    ),
    "logistics": (
        "Ravi, dispatch lead at FleetLine Logistics, which trucks the brand's goods to the "
        "platform. Short, practical replies. Signs off as Ravi, FleetLine."
    ),
    "support": "SwiftCart seller support. Formal ticket replies, signed SwiftCart Seller Support.",
}
PLATFORM_PERSONAS = {
    "minuto": {
        "platform_am": (
            "Arjun, partner success manager at Minuto, a quick commerce platform. Careful and "
            "data-driven, wants numbers before he acts. Signs off as Arjun, Minuto Partner "
            "Success."
        ),
        "support": "Minuto brand care desk. Brief, formal ticket replies, signed Minuto Brand"
        " Care.",
    },
}
SIGN_OFF = {
    "swiftcart": {
        "platform_am": "Priya\nSwiftCart Brand Partnerships",
        "support": "SwiftCart Seller Support",
    },
    "minuto": {"platform_am": "Arjun\nMinuto Partner Success", "support": "Minuto Brand Care"},
}


@dataclass(order=True)
class Job:
    at_h: int
    seq: int
    run: Callable[[], None] = field(compare=False)


class Counterparts:
    def __init__(self, conn: psycopg.Connection, world: World, llm: bool = False):
        self.conn, self.world = conn, world
        self.llm = llm and bool(os.environ.get("ANTHROPIC_API_KEY"))
        self.jobs: list[Job] = []
        self._seq = 0
        self._last_extra_run: dict[tuple[str, str], int] = {}

    def _platform(self, msg: dict) -> str:
        """Whose people a message is for: the platform it names, else the run's first."""
        code = msg.get("platform")
        return code if code in self.world.platforms else self.world.default_platform

    # ------------------------------------------------------------------ inbox

    def receive_email(self, now, case_id, action_id, to: str, email: dict) -> int:
        plat = self._platform(email)
        msg_id = self._message(
            now, case_id, action_id, "out", to, email["subject"], email["body"],
            platform=None if to == "logistics" else plat,
        )  # fmt: skip
        if to == "logistics":
            outcome, reply, fix, fix_delay = self._logistics(email, plat)
        else:
            outcome, reply, fix, fix_delay = self._platform_am(email, plat)
        self._reply(now, case_id, action_id, to, email, outcome, reply, fix, fix_delay, plat)
        return msg_id

    def receive_ticket(self, now, case_id, action_id, ticket: dict) -> int:
        plat = self._platform(ticket)
        msg_id = self._message(
            now, case_id, action_id, "out", "platform_am", ticket["subject"], ticket["body"],
            platform=plat,
        )  # fmt: skip
        outcome, reply, fix, fix_delay = self._support(ticket, plat)
        self._reply(
            now, case_id, action_id, "support", ticket, outcome, reply, fix, fix_delay, plat
        )
        return msg_id

    def tick(self) -> None:
        """Run everything due by the world's current hour (call right after World.step)."""
        self.jobs.sort()
        while self.jobs and self.jobs[0].at_h <= self.world.hour:
            self.jobs.pop(0).run()
        self.conn.commit()

    # -------------------------------------------------------- hidden rules

    def _platform_am(self, email: dict, plat: str | None = None):
        w = self.world
        plat = plat or w.default_platform
        rules = PLATFORM_RULES[plat]
        req, sku = email.get("request"), email.get("sku")
        # Only this platform's own stores: another platform's stores mean nothing to it.
        stores = [s for s in email.get("stores", []) if w.platform_of(s) == plat]
        tables = {e["table"] for e in email.get("evidence", [])}
        if req not in ("raise_reorder_levels", "resume_dispatch", "extra_refill") or not sku:
            return "needs_more", "Which product and which stores? Please share the data.", None, 0
        k = w.sku_index[sku]
        has_data = any(need <= tables for need in rules["needs"][req])
        ask = NEEDS_MORE[plat][req]
        reply_h = rules["reply_hours"]["platform_am"]

        if req == "raise_reorder_levels":
            if not stores or not has_data:
                return "needs_more", ask, None, 0
            cut = [
                s for s in stores if w.rop[w.store_index[s], k] < w.base_rop[w.store_index[s], k]
            ]
            if not cut:
                return "declined", "Those stores are already at our standard levels.", None, 0
            wait = _hours_to_next_cycle(w, w.hour + reply_h, plat)
            return (
                "agreed",
                f"Agreed. Restoring reorder levels in {len(cut)} stores from the next cycle.",
                lambda: w.restore_reorder_levels(cut, [sku]),
                reply_h + wait,
            )

        if req == "resume_dispatch":
            if not stores or not has_data:
                return "needs_more", ask, None, 0
            stalled = [s for s in stores if w.dispatch_stalled[w.store_index[s], k]]
            if not stalled:
                return "declined", "Dispatch to those stores is running normally.", None, 0

            def fix():
                w.resume_dispatch(stalled, [sku])
                w.extra_refill([sku], plat)

            return (
                "agreed",
                f"Sorry. Dispatch to {len(stalled)} stores is back on; a run leaves now.",
                fix,
                reply_h,
            )

        # extra_refill
        if not has_data:
            return "needs_more", ask, None, 0
        last = self._last_extra_run.get((plat, sku))
        if last is not None and w.hour - last < rules["extra_run_gap_hours"]:
            return "declined", "We already sent an extra run for this product today.", None, 0
        if w.platform(plat).wh[k] <= 0:
            return "declined", "Our mother hub has no stock of this product to send.", None, 0
        self._last_extra_run[plat, sku] = w.hour
        return (
            "agreed",
            "Done. An extra hub-to-store run is on its way for this product.",
            lambda: w.extra_refill([sku], plat),
            1,
        )

    def _logistics(self, email: dict, plat: str | None = None):
        """The brand's logistics partner: fixes the slots at the hub the email is about."""
        w = self.world
        sku = email.get("sku")
        if email.get("request") != "fix_slots" or not sku or not email.get("po_numbers"):
            return "needs_more", "Which PO numbers? I need them to check the bookings.", None, 0
        if not w.platform(plat).slot_missed[w.sku_index[sku]]:
            return "declined", "Our trucks for that product have been on time.", None, 0
        return (
            "agreed",
            "Checked. Moving those trucks to an earlier departure so they make the slot.",
            lambda: w.fix_delivery_slots(sku, plat),
            REPLY_HOURS["logistics"],
        )

    def _support(self, ticket: dict, plat: str | None = None):
        w = self.world
        plat = plat or w.default_platform
        fix_hours = PLATFORM_RULES[plat]["ticket_fix_hours"]
        sku, issue = ticket.get("sku"), ticket.get("issue")
        stores = [s for s in ticket.get("stores", []) if w.platform_of(s) == plat]
        if not sku or not stores or not ticket.get("evidence"):
            return "needs_more", "Please attach the affected stores and the data.", None, 0
        k = w.sku_index[sku]
        idx = [w.store_index[s] for s in stores]
        if issue == "phantom":
            bad = [s for s, i in zip(stores, idx, strict=True) if w.ghost[i, k] > 0]
            if not bad:
                return "declined", "A shelf count found the stock matches our system.", None, 0
            return (
                "agreed",
                f"Ticket accepted. Cycle count scheduled for {len(bad)} stores.",
                lambda: w.cycle_count(bad, [sku]),
                fix_hours["phantom"],
            )
        bad = [s for s, i in zip(stores, idx, strict=True) if w.listing[i, k] != LISTED]
        if not bad:
            return "declined", "The product is live in those stores.", None, 0
        return (
            "agreed",
            f"Ticket accepted. The listing will be restored in {len(bad)} stores.",
            lambda: w.relist(bad, [sku]),
            fix_hours["listing"],
        )

    # ------------------------------------------------------------ plumbing

    def _reply(
        self, now, case_id, action_id, who, sent, outcome, gist, fix, fix_delay, plat=None
    ) -> None:
        h = self.world.hour
        plat = plat or self.world.default_platform
        hours = REPLY_HOURS[who] if who == "logistics" else PLATFORM_RULES[plat]["reply_hours"][who]
        reply_h = h + hours
        counterpart = "logistics" if who == "logistics" else "platform_am"

        def send_reply():
            body, model = self._write(who, sent, outcome, gist, case_id, plat)
            self._message(
                self.world.ts(reply_h), case_id, action_id, "in", counterpart,
                f"Re: {sent['subject']}", body, model, outcome,
                platform=None if who == "logistics" else plat,
            )  # fmt: skip

        self._schedule(reply_h, send_reply)
        if fix is not None:
            self._schedule(h + max(fix_delay, hours), fix)

    def _schedule(self, at_h: int, fn) -> None:
        self._seq += 1
        self.jobs.append(Job(at_h, self._seq, fn))

    def _write(
        self,
        who: str,
        sent: dict,
        outcome: str,
        gist: str,
        case_id: int | None = None,
        plat: str | None = None,
    ) -> tuple[str, str | None]:
        plat = plat or getattr(self.world, "default_platform", "swiftcart")
        sign = "Ravi\nFleetLine Logistics" if who == "logistics" else SIGN_OFF[plat][who]
        persona = PLATFORM_PERSONAS.get(plat, {}).get(who) or PERSONAS[who]
        template = f"Hi,\n\n{gist}\n\n{sign}"
        if not self.llm:
            return template, None
        try:
            import anthropic

            prompt = (
                f"Email you received:\nSubject: {sent['subject']}\n\n"
                f"{sent['body']}\n\nYour decision ({outcome}): {gist}"
            )
            with tracing.observation(
                f"persona.{who}",
                as_type="generation",
                model=PERSONA_MODEL,
                model_parameters={"max_tokens": 400},
                run_id=self.world.run_id,
                case_id=case_id,
                metadata={"persona": who, "outcome": outcome},
                input=prompt,
            ) as gen:
                resp = anthropic.Anthropic().messages.create(
                    model=PERSONA_MODEL,
                    max_tokens=400,
                    system=[
                        {
                            "type": "text",
                            "text": "You write short email replies in character. "
                            f"You are {persona} Reply in plain text, 2 to 4 sentences, "
                            "no subject line. Say exactly what the decision note says, no more.",
                            "cache_control": {"type": "ephemeral"},
                        }
                    ],
                    messages=[{"role": "user", "content": prompt}],
                )
                gen.llm_response(resp)
                text = "".join(b.text for b in resp.content if b.type == "text").strip()
                gen.update(output=text)
            return (text or template), PERSONA_MODEL
        except Exception:
            return template, None

    def _message(self, ts, case_id, action_id, direction, counterpart, subject, body,
                 model=None, outcome=None, platform=None) -> int:  # fmt: skip
        if isinstance(ts, int):
            ts = self.world.ts(ts)
        return self.conn.execute(
            "insert into messages (run_id, case_id, action_id, sim_ts, direction, counterpart,"
            " subject, body, model, outcome, platform)"
            " values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id",
            (self.world.run_id, case_id, action_id, ts, direction, counterpart, subject, body,
             model, outcome, platform),
        ).fetchone()[0]  # fmt: skip


def _hours_to_next_cycle(w: World, from_h: int, plat: str | None = None) -> int:
    hours = w.platform(plat).spec.store_cycle_hours if plat else C.STORE_CYCLE_HOURS
    h = from_h
    while w.hour_of_day(h) not in hours:
        h += 1
    return h - from_h
