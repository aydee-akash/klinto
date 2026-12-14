"""Resolver agent: turns a finding into a plan of actions, runs the ones that may run, and carries
out the ones a human approved.

The plan per cause is a playbook in code (guardrails, not prompts):

  short_shipment       urgent shipment (OR-Tools picks the DCs)                    needs approval
  po_problem/unfilled  remind the brand's order desk to confirm POs                auto
                       urgent shipment to cover the gap                            needs approval
  po_problem/slot      email the logistics partner with the PO numbers             needs approval
                       urgent shipment to cover the gap                            needs approval
  platform/low_reorder email the platform AM to restore reorder levels             needs approval
  platform/stalled     email the platform AM to resume dispatch                    needs approval
  demand_spike         email the platform AM for an extra refill run               needs approval
                       urgent shipment if the hub will run short                   needs approval
                       note the spike against the forecast                         auto
  listing_problem      ticket to platform support (listing, or a shelf count)      auto
  warehouse_rejection  flag the batch to the brand warehouse                       auto
                       replacement shipment from a checked batch                   needs approval

Ads are paused and resumed by the Ads controller (agent/ads.py), for every cause.

Platforms: a case is one SKU on one platform, and every action goes to that platform: the email
to its account manager, the ticket to its support desk, the shipment to its mother hub, the PO
reminder and batch flag about its POs and its hub. When the same product is short at two
platforms' hubs, one optimizer call splits the brand's stock between them.

Replies: when a counterpart answers an email or ticket with "needs more" (they want more data
before acting), the Resolver proposes one follow-up to the same person with the recent sales rows
of the affected stores attached. Its tier is the original's (an email still needs approval).
Learned within the run: once a platform's account manager (or support desk) has asked for more,
later emails (or tickets) to them carry the sales rows from the start.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import psycopg
from psycopg.types.json import Jsonb

from agent import communicator
from agent.investigator import describe
from agent.optimizer import Need, allocate_hubs
from agent.platforms import PlatformInfo, run_platforms
from agent.tools import OWNER, TIER, GuardrailError, Tools

ACTOR = "resolver"
COVER_DAYS = 2.0  # urgent shipments top the mother hub up to this many days of city sales
REPEAT_WINDOW = timedelta(hours=24)  # do not repeat the same action on a case within this
SOURCE_NAME = {"brand": "Bengaluru DC", "brand_alt": "Chennai DC"}
ACTIVE = ("open", "investigating", "awaiting_approval", "resolving")
FOLLOW_UP_KINDS = ("email_platform", "raise_ticket")


@dataclass
class Spec:
    kind: str
    title: str
    params: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.params.get('request') or self.params.get('issue') or ''}"


class Resolver:
    def __init__(
        self, conn: psycopg.Connection, run_id: int, tools: Tools, comms_method: str = "auto"
    ):
        self.conn, self.run_id, self.tools, self.comms = conn, run_id, tools, comms_method
        self.platforms: dict[str, PlatformInfo] = run_platforms(conn, run_id)
        self.multi = len(self.platforms) > 1

    def _platform(self, code: str | None) -> PlatformInfo:
        return self.platforms.get(code) or next(iter(self.platforms.values()))

    # ------------------------------------------------------------------ tick

    def tick(self, now: datetime) -> dict:
        self._drop_moot(now)
        planned = self._plan_new_findings(now)
        planned += self._follow_up(now)
        executed = self._execute(now, ("approved",))
        return {"planned": planned, "executed": executed}

    def _drop_moot(self, now: datetime) -> None:
        """Proposals on a case that recovered before anyone approved them are no longer needed."""
        rows = self.conn.execute(
            """
            update actions a set status = 'superseded'
            from cases c
            where c.id = a.case_id and a.run_id = %s and a.status = 'proposed'
              and c.status in ('recovered', 'closed')
            returning a.id, a.case_id
            """,
            (self.run_id,),
        ).fetchall()
        for aid, cid in rows:
            self._log(now, "action_superseded", cid, {"action_id": aid, "why": "case recovered"})

    # ------------------------------------------------------------- planning

    def _plan_new_findings(self, now: datetime) -> list[int]:
        rows = self.conn.execute(
            """
            select distinct on (f.case_id) f.id, f.case_id
            from findings f join cases c on c.id = f.case_id
            where f.run_id = %s and c.status in ('open', 'investigating', 'awaiting_approval',
                                                 'resolving')
            order by f.case_id, f.sim_ts desc, f.id desc
            """,
            (self.run_id,),
        ).fetchall()
        done = {
            r[0]
            for r in self.conn.execute(
                "select distinct finding_id from actions"
                " where run_id = %s and finding_id is not null",
                (self.run_id,),
            )
        }
        todo = [(fid, cid) for fid, cid in rows if fid not in done]
        if not todo:
            return []
        plans = {cid: (fid, self._playbook(fid, cid, now)) for fid, cid in todo}
        self._size_shipments(plans, now)
        new_ids = []
        for cid, (fid, specs) in plans.items():
            self.conn.execute(
                "update actions set status = 'superseded'"
                " where case_id = %s and status = 'proposed'",
                (cid,),
            )
            recent = {
                f"{k}:{(p or {}).get('request') or (p or {}).get('issue') or ''}"
                for k, p in self.conn.execute(
                    "select kind, params from actions where case_id = %s and sim_ts > %s"
                    " and status in ('approved', 'executed')",
                    (cid, now - REPEAT_WINDOW),
                )
            }
            for spec in specs:
                if spec.key in recent:
                    continue
                new_ids.append(self._propose(now, cid, fid, spec))
            self._execute(now, ("proposed",), case_id=cid, tier="auto")
            waiting = self.conn.execute(
                "select 1 from actions where case_id = %s and status = 'proposed' limit 1", (cid,)
            ).fetchone()
            self._set_status(cid, now, "awaiting_approval" if waiting else "resolving")
        return new_ids

    def _context(self, finding_id: int, case_id: int, now: datetime) -> dict:
        f = self.conn.execute(
            "select causes, primary_cause, signals from findings where id = %s", (finding_id,)
        ).fetchone()
        sku_code, sku_name, sku_id, price, platform = self.conn.execute(
            "select k.code, k.name, k.id, k.mrp, c.platform from cases c"
            " join skus k on k.id = c.sku_id where c.id = %s",
            (case_id,),
        ).fetchone()
        plat = self._platform(platform)
        stores = self.conn.execute(
            "select distinct s.code, s.area from alerts a join stores s on s.id = a.store_id"
            " where a.case_id = %s order by s.area",
            (case_id,),
        ).fetchall()
        evidence: dict[str, list[dict]] = {}
        for cause, table, row_id, claim in self.conn.execute(
            "select cause, source_table, source_row_id, claim from evidence where finding_id = %s"
            " order by id",
            (finding_id,),
        ):
            evidence.setdefault(cause, []).append(
                {"table": table, "row_id": row_id, "claim": claim}
            )
        return {
            "causes": f[0],
            # earlier cases with the same cause (agent/learn.py), by cause
            "repeats": {r["cause"]: r for r in (f[2] or {}).get("repeat", {}).get("of", [])},
            "sku": sku_code,
            "sku_id": sku_id,
            "sku_name": sku_name,
            "price": float(price),
            "stores": [s[0] for s in stores],
            "store_names": [s[1] for s in stores],
            "evidence": evidence,
            "now": now,
            "case_id": case_id,
            "run_id": self.run_id,
            # whose stores these are: the email, ticket and shipment all go to this platform
            "platform": plat.code,
            "platform_name": plat.name,
            "am_name": plat.am_name,
            "support_name": plat.support_name,
            "hub_code": plat.hub_code,
            "multi_platform": self.multi,
        }

    def _playbook(self, finding_id: int, case_id: int, now: datetime) -> list[Spec]:
        ctx = self._context(finding_id, case_id, now)
        specs: list[Spec] = []
        name = ctx["sku_name"]
        for c in ctx["causes"]:
            cause, variant = c["cause"], c["variant"]
            ev = ctx["evidence"].get(cause, [])
            if cause == "short_shipment":
                specs.append(self._shipment_spec(ctx, fresh=False))
            elif cause == "po_problem" and variant == "unfilled":
                whose = f" from {ctx['platform_name']}" if self.multi else ""
                specs.append(
                    Spec("chase_po", f"Remind our order desk to confirm open POs{whose} for {name}",
                         {"sku": ctx["sku"], "platform": ctx["platform"]})
                )  # fmt: skip
                specs.append(self._shipment_spec(ctx, fresh=False))
            elif cause == "po_problem":
                pos = self._po_numbers(ev)
                specs.append(
                    self._email_spec(ctx, "email_logistics", "logistics", "fix_slots", ev,
                                     {"po_numbers": pos, "hub_code": ctx["hub_code"]})
                )  # fmt: skip
                specs.append(self._shipment_spec(ctx, fresh=False))
            elif cause == "platform_not_moving":
                request = "raise_reorder_levels" if variant == "low_reorder" else "resume_dispatch"
                rep = ctx["repeats"].get(cause)  # the email cites the earlier case
                specs.append(
                    self._email_spec(ctx, "email_platform", "platform_am", request, ev,
                                     {"repeat_of": rep} if rep else None)
                )  # fmt: skip
            elif cause == "demand_spike":
                specs.append(
                    self._email_spec(ctx, "email_platform", "platform_am", "extra_refill", ev)
                )
                specs.append(self._shipment_spec(ctx, fresh=False))
                specs.append(
                    Spec("update_forecast", f"Note the demand spike for {name} in the forecast",
                         {"sku": ctx["sku"], "platform": ctx["platform"]})
                )  # fmt: skip
            elif cause == "listing_problem":
                issue = "phantom" if variant == "phantom" else "listing"
                specs.append(self._ticket_spec(ctx, issue, ev))
            elif cause == "warehouse_rejection":
                specs.append(
                    Spec("flag_batch",
                         f"Flag the rejected {name} batch to our DC ({describe(cause, variant)})",
                         {"sku": ctx["sku"], "reason": variant, "platform": ctx["platform"]})
                )  # fmt: skip
                specs.append(self._shipment_spec(ctx, fresh=True))
        # one of each kind per plan (stacked causes can ask for two shipments)
        seen, out = set(), []
        for s in specs:
            if s.key not in seen:
                seen.add(s.key)
                out.append(s)
        return out

    def _shipment_spec(self, ctx: dict, fresh: bool) -> Spec:
        return Spec(
            "urgent_shipment",
            "",
            {"sku": ctx["sku"], "sku_id": ctx["sku_id"], "price": ctx["price"], "fresh": fresh,
             "platform": ctx["platform"]},
        )  # fmt: skip

    def _asked_for_more(self, ctx: dict, ticket: bool) -> bool:
        """Has this platform's account manager (or support desk) replied "needs more" before?"""
        row = self.conn.execute(
            """
            select 1 from messages m join actions a on a.id = m.action_id
            where m.run_id = %s and m.direction = 'in' and m.outcome = 'needs_more'
              and m.source = 'sim' and m.counterpart = 'platform_am'
              and coalesce(m.platform, 'swiftcart') = %s and a.agent = %s
              and (a.kind = 'raise_ticket') = %s and m.sim_ts <= %s
            limit 1
            """,
            (self.run_id, ctx["platform"], ACTOR, ticket, ctx["now"]),
        ).fetchone()
        return row is not None

    def _with_sales(self, ctx: dict, ev: list[dict], ticket: bool) -> list[dict]:
        if not self._asked_for_more(ctx, ticket):
            return ev
        have = {(e["table"], e["row_id"]) for e in ev}
        sales = self._sales_rows(ctx["case_id"], ctx["now"])
        return ev + [e for e in sales if (e["table"], e["row_id"]) not in have]

    def _email_spec(self, ctx, kind, to, request, ev, extra=None) -> Spec:
        if to == "platform_am":
            ev = self._with_sales(ctx, ev, ticket=False)
        d, model = communicator.draft(
            kind, request, {**ctx, "evidence": ev, **(extra or {})}, self.comms
        )
        what = {
            "raise_reorder_levels": "restore reorder levels",
            "resume_dispatch": "resume dispatch",
            "extra_refill": "send an extra refill run",
            "fix_slots": "fix the missed delivery slots",
        }[request]
        who = "the logistics partner" if to == "logistics" else "the platform account manager"
        if self.multi and to != "logistics":
            who = f"the {ctx['platform_name']} account manager"
        return Spec(
            kind,
            f"Email {who} to {what}",
            {
                "to": to,
                "platform": ctx["platform"],
                "request": request,
                "sku": ctx["sku"],
                "stores": ctx["stores"],
                "evidence": ev,
                "subject": d.subject,
                "body": d.body,
                "model": model,
                **(extra or {}),
            },
        )

    def _ticket_spec(self, ctx, issue, ev) -> Spec:
        ev = self._with_sales(ctx, ev, ticket=True)
        d, model = communicator.draft("raise_ticket", issue, {**ctx, "evidence": ev}, self.comms)
        what = "a shelf count" if issue == "phantom" else "the listing restored"
        desk = f"{ctx['platform_name']} support" if self.multi else "platform support"
        return Spec(
            "raise_ticket",
            f"Ticket to {desk}: get {what}",
            {
                "platform": ctx["platform"],
                "issue": issue,
                "sku": ctx["sku"],
                "stores": ctx["stores"],
                "evidence": ev,
                "subject": d.subject,
                "body": d.body,
                "model": model,
            },
        )

    def _po_numbers(self, ev: list[dict]) -> list[str]:
        ids = [e["row_id"] for e in ev if e["table"] == "po_events"]
        if not ids:
            return []
        return [
            r[0]
            for r in self.conn.execute(
                "select distinct o.po_number from po_events e"
                " join purchase_orders o on o.id = e.po_id"
                " where e.id = any(%s) order by 1",
                (ids,),
            )
        ]

    def _size_shipments(self, plans: dict, now: datetime) -> None:
        """Size all proposed urgent shipments in one optimizer call (shared trucks and stock,
        split between platforms when the same product is short at more than one hub)."""
        ships = [s for _, specs in plans.values() for s in specs if s.kind == "urgent_shipment"]
        if not ships:
            return
        needs = []
        for s in ships:
            p = s.params
            plat = self._platform(p.get("platform"))
            daily = self._city_daily(p["sku_id"], now, plat)
            hub, transit = self._hub_position(p["sku_id"], now, plat)
            stock = self._brand_stock(p["sku_id"], now)
            shortfall = math.ceil(COVER_DAYS * daily - hub - transit)
            p |= {
                "daily": round(daily),
                "hub": hub,
                "in_transit": transit,
                "shortfall": max(0, shortfall),
            }
            if self.multi:
                p["hub_code"] = plat.hub_code
            needs.append(Need(p["sku"], shortfall, p["price"], daily, stock, plat.code))
        plan = allocate_hubs(needs)
        for _, specs in plans.values():
            for s in list(specs):
                if s.kind != "urgent_shipment":
                    continue
                plat = self._platform(s.params.get("platform"))
                lines = plan.get((s.params["sku"], plat.code), {})
                if not lines:  # hub is fine, or nothing to send
                    specs.remove(s)
                    continue
                s.params["lines"] = [{"source": k, "qty": q} for k, q in lines.items()]
                total = sum(lines.values())
                parts = ", ".join(f"{q} from {SOURCE_NAME[k]}" for k, q in lines.items())
                kind = "Replacement" if s.params["fresh"] else "Urgent"
                hub = f"the {plat.name} mother hub" if self.multi else "the mother hub"
                s.title = f"{kind} shipment: {total} units to {hub} ({parts})"

    def _only(self, plat: PlatformInfo, col: str, store: bool) -> tuple[str, dict]:
        """SQL limiting a store or warehouse column to one platform (nothing with one platform)."""
        if not self.multi:
            return "", {}
        if store:
            return f" and {col} = any(%(pstores)s)", {"pstores": plat.store_ids}
        return f" and {col} = %(hub)s", {"hub": plat.hub_id}

    def _city_daily(self, sku_id: int, now: datetime, plat: PlatformInfo | None = None) -> float:
        """Expected sales of the SKU over the next 24 hours, on one platform's stores."""
        extra, args = self._only(plat or self._platform(None), "store_id", store=True)
        r = self.conn.execute(
            """
            select coalesce(sum(units), 0) from forecasts
            where run_id = %(run)s and sku_id = %(sku)s
              and made_at = (select max(made_at) from forecasts
                             where run_id = %(run)s and made_at <= %(now)s)
              and ts >= %(now)s and ts < %(until)s"""
            + extra,
            {"run": self.run_id, "sku": sku_id, "now": now, "until": now + timedelta(hours=24),
             **args},
        ).fetchone()  # fmt: skip
        return float(r[0] or 0.0)

    def _hub_position(
        self, sku_id: int, now: datetime, plat: PlatformInfo | None = None
    ) -> tuple[int, int]:
        plat = plat or self._platform(None)
        extra, args = self._only(plat, "x.id", store=False)
        hub = self.conn.execute(
            """
            select w.stock_units from warehouse_hourly w join warehouses x on x.id = w.warehouse_id
            where x.run_id = %(run)s and x.owner = 'platform' and w.sku_id = %(sku)s
              and w.ts < %(now)s"""
            + extra
            + """
            order by w.ts desc limit 1
            """,
            {"run": self.run_id, "sku": sku_id, "now": now, **args},
        ).fetchone()
        # Only trucks due at the hub soon count: one waiting for a rebooked slot days away
        # does not fill today's shelves.
        extra, args = self._only(plat, "s.to_warehouse_id", store=False)
        transit = self.conn.execute(
            """
            select coalesce(sum(s.qty_shipped), 0) from shipments s
            join purchase_orders o on o.id = s.po_id
            where s.run_id = %(run)s and o.sku_id = %(sku)s and s.dispatched_at <= %(now)s
              and not exists (select 1 from qc_inspections q where q.shipment_id = s.id)
              and (select max(d.slot_start) from delivery_slots d where d.po_id = s.po_id)
                  between %(now)s and %(now)s + interval '24 hours'"""
            + extra,
            {"run": self.run_id, "sku": sku_id, "now": now, **args},
        ).fetchone()
        return (hub[0] if hub else 0), int(transit[0])

    def _brand_stock(self, sku_id: int, now: datetime) -> dict[str, int]:
        rows = self.conn.execute(
            """
            select distinct on (x.id) x.code, w.stock_units
            from warehouse_hourly w join warehouses x on x.id = w.warehouse_id
            where x.run_id = %s and x.owner = 'brand' and w.sku_id = %s and w.ts < %s
            order by x.id, w.ts desc
            """,
            (self.run_id, sku_id, now),
        ).fetchall()
        by_code = dict(rows)
        return {"brand": by_code.get("TF-BLR-DC", 0), "brand_alt": by_code.get("TF-MAA-DC", 0)}

    # ------------------------------------------------------------- replies

    def _follow_up(self, now: datetime) -> list[int]:
        """Answer a "needs more" reply once: the same request to the same person, with the
        affected stores' recent sales rows attached. Returns the new action ids."""
        rows = self.conn.execute(
            """
            select distinct on (a.id) a.id, a.case_id, a.finding_id, a.kind, a.title, a.params
            from messages m
            join actions a on a.id = m.action_id
            join cases c on c.id = a.case_id
            where m.run_id = %s and m.direction = 'in' and m.outcome = 'needs_more'
              and m.source = 'sim' and m.sim_ts <= %s
              and a.agent = %s and a.kind = any(%s) and c.status = any(%s)
              and not (a.params ? 'follow_up_of')
              and not exists (select 1 from actions f where f.case_id = a.case_id
                                and f.params ->> 'follow_up_of' = a.id::text)
            order by a.id
            """,
            (self.run_id, now, ACTOR, list(FOLLOW_UP_KINDS), list(ACTIVE)),
        ).fetchall()
        new_ids = []
        for aid, cid, fid, kind, title, params in rows:
            sales = self._sales_rows(cid, now)
            have = {(e["table"], e["row_id"]) for e in params.get("evidence", [])}
            extra = [e for e in sales if (e["table"], e["row_id"]) not in have]
            if not extra:
                continue
            ev = params.get("evidence", []) + extra
            ctx = self._context(fid, cid, now) if fid else None
            if ctx is None:
                continue
            ctx = {**ctx, "evidence": ev, **{k: params[k] for k in ("po_numbers",) if k in params}}
            draft_kind = "raise_ticket" if kind == "raise_ticket" else kind
            request = params.get("issue") if kind == "raise_ticket" else params.get("request")
            d, model = communicator.draft(draft_kind, request, ctx, self.comms, follow_up=True)
            spec = Spec(
                kind,
                f"Follow-up: {title[0].lower()}{title[1:]}, with recent sales attached",
                {**params, "stores": ctx["stores"], "evidence": ev, "subject": d.subject,
                 "body": d.body, "model": model, "follow_up_of": aid},
            )  # fmt: skip
            new_ids.append(self._propose(now, cid, fid, spec))
            if TIER[kind] == "auto":
                self._execute(now, ("proposed",), case_id=cid, tier="auto")
            else:
                self._set_status(cid, now, "awaiting_approval")
        return new_ids

    def _sales_rows(self, case_id: int, now: datetime) -> list[dict]:
        """The latest hourly row per affected store: stock on the shelf and units sold."""
        rows = self.conn.execute(
            """
            select distinct on (h.store_id) h.id, h.ts, h.stock_units, h.units_sold,
                   h.units_cancelled, s.area
            from store_hourly h
            join stores s on s.id = h.store_id
            join cases c on c.id = %(case)s and c.sku_id = h.sku_id
            where h.run_id = %(run)s and h.ts < %(now)s and h.ts >= %(now)s - interval '6 hours'
              and h.store_id in (select store_id from alerts where case_id = %(case)s)
            order by h.store_id, h.ts desc
            """,
            {"case": case_id, "run": self.run_id, "now": now},
        ).fetchall()
        return [
            {
                "table": "store_hourly",
                "row_id": rid,
                "claim": f"{area}: sold {sold} units in the hour from {ts:%a %d %b %H:%M},"
                f" {stock} left on the shelf"
                + (f", {cancelled} orders cancelled" if cancelled else ""),
            }
            for rid, ts, stock, sold, cancelled, area in rows
        ]

    # ------------------------------------------------------------ execution

    def _propose(self, now: datetime, case_id: int, finding_id: int, spec: Spec) -> int:
        aid = self.conn.execute(
            "insert into actions (run_id, case_id, finding_id, sim_ts, agent, kind, tier, title,"
            " params) values (%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id",
            (self.run_id, case_id, finding_id, now, ACTOR, spec.kind, TIER[spec.kind], spec.title,
             Jsonb(spec.params)),
        ).fetchone()[0]  # fmt: skip
        self._log(now, "action_proposed", case_id, {"action_id": aid, "kind": spec.kind,
                                                     "tier": TIER[spec.kind]})  # fmt: skip
        return aid

    def _execute(self, now, statuses, case_id=None, tier=None) -> list[int]:
        rows = self.conn.execute(
            """
            select id, case_id, kind, tier, params, approved_by from actions
            where run_id = %s and status = any(%s)
              and (%s::bigint is null or case_id = %s) and (%s::text is null or tier = %s)
            order by id
            """,
            (self.run_id, list(statuses), case_id, case_id, tier, tier),
        ).fetchall()
        done = []
        for aid, cid, kind, t, params, approved_by in rows:
            if t == "needs_approval" and not approved_by:
                raise GuardrailError(f"action {aid} ({kind}) needs a human approval first")
            try:
                result = self._run(now, aid, cid, kind, params)
                status = "executed"
            except GuardrailError:
                raise
            except Exception as e:  # a failed tool call is recorded, not fatal
                result, status = {"error": f"{type(e).__name__}: {e}"}, "failed"
            self.conn.execute(
                "update actions set status = %s, executed_at = %s, result = %s where id = %s",
                (status, now, Jsonb(result), aid),
            )
            self._log(now, "action_" + status, cid, {"action_id": aid, "kind": kind})
            done.append(aid)
            if t == "needs_approval":
                waiting = self.conn.execute(
                    "select 1 from actions where case_id = %s"
                    " and status in ('proposed', 'approved')"
                    " limit 1",
                    (cid,),
                ).fetchone()
                if not waiting:
                    self._set_status(cid, now, "resolving")
        return done

    def _run(self, now, aid, cid, kind, p) -> dict:
        agent = OWNER[kind]
        t = self.tools
        plat = p.get("platform")
        if kind == "urgent_shipment":
            return {
                "shipments": t.urgent_shipment(
                    agent, now, cid, p["sku"], p["lines"], p["fresh"], platform=plat
                )
            }
        if kind == "chase_po":
            return {"open_pos": t.confirm_pos(agent, now, cid, p["sku"], platform=plat)}
        if kind == "flag_batch":
            t.fix_quality(agent, now, cid, p["sku"], platform=plat)
            return {"flagged": True}
        if kind in ("email_platform", "email_logistics"):
            return {"message_id": t.send_email(agent, now, cid, aid, p["to"], p)}
        if kind == "raise_ticket":
            return {"message_id": t.raise_ticket(agent, now, cid, aid, p)}
        if kind == "update_forecast":
            return {"noted": True}
        raise GuardrailError(f"the resolver cannot run {kind}")

    def _set_status(self, case_id: int, now: datetime, status: str) -> None:
        self.conn.execute(
            "update cases set status = %s, updated_at = %s where id = %s"
            " and status in ('open', 'investigating', 'awaiting_approval', 'resolving')",
            (status, now, case_id),
        )

    def _log(self, now, action, case_id, details) -> None:
        self.conn.execute(
            "insert into audit_log (run_id, sim_ts, actor, action, case_id, details)"
            " values (%s,%s,%s,%s,%s,%s)",
            (self.run_id, now, ACTOR, action, case_id, Jsonb(details)),
        )
