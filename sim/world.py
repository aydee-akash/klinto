"""The simulated world: dark stores, the platforms' mother hubs, the brand's DCs, POs, ads.

Time runs in hours on a SimPy clock. Within each hour, work happens in a fixed order, set by
small offsets, so runs are deterministic for a given seed:

    +0.00 injections start or end     +0.15 brand: production, POs, shipments
    +0.05 arrivals (trucks, shipments) +0.50 demand, sales, ads, then the hourly snapshot
    +0.10 platforms: store refills, POs

`World.step(hours)` advances the clock and writes the new rows to Postgres, so agents can act
between steps (pause ads now, an urgent shipment later).

Platforms: SwiftCart always runs the way it always has; a scenario can add Minuto
(`platforms: [swiftcart, minuto]`). Each platform has its own stores (store arrays are stacked,
SwiftCart's first), its own mother hub, its own rules (sim/config.py PlatformSpec), its own POs
and its own random streams, so adding Minuto never moves a single SwiftCart draw. The brand and its
two DCs are shared: they supply whichever hub orders.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
import psycopg
import simpy
from psycopg.types.json import Jsonb

from sim import config as C
from sim.scenario import ALL_PLATFORMS, Injection, Scenario

P_INJECT, P_ARRIVE, P_PLATFORM, P_BRAND, P_DEMAND = 0.0, 0.05, 0.10, 0.15, 0.50

LISTED, DELISTED, NOT_SERVICEABLE = 0, 1, 2
LISTING_NAME = {LISTED: "listed", DELISTED: "delisted", NOT_SERVICEABLE: "not_serviceable"}

# Random streams per platform: [seed, base + 0] demand, + 1 ads, + 2 QC. SwiftCart keeps the
# streams it always had (0, 1, 2).
STREAM_BASE = {"swiftcart": 0, "minuto": 10}
DEFAULT_SHIP_SHARE = 0.25  # a short shipment aimed at one platform: share of each PO shipped


@dataclass
class PurchaseOrder:
    id: int
    number: str
    k: int
    qty: int
    raised_h: int
    confirmed: bool = False
    closed: bool = False
    platform: str = C.DEFAULT_PLATFORM
    expiry_hours: int = C.PO_EXPIRY_HOURS

    @property
    def expires_h(self) -> int:
        return self.raised_h + self.expiry_hours


class Platform:
    """One platform's slice of the world: its stores (a contiguous block of the store arrays),
    its mother hub stock, its rules and its random streams."""

    def __init__(self, spec: C.PlatformSpec, start: int, seed: int, n_skus: int):
        self.spec, self.code, self.name = spec, spec.code, spec.name
        self.sl = slice(start, start + len(spec.stores))
        self.idx = list(range(self.sl.start, self.sl.stop))
        base = STREAM_BASE[spec.code]
        self.rng = np.random.default_rng([seed, base + 0])  # demand
        self.ads_rng = np.random.default_rng([seed, base + 1])
        self.qc_rng = np.random.default_rng([seed, base + 2])
        K = n_skus
        self.wh = np.zeros(K, dtype=np.int64)
        self.city_daily = np.zeros(K)
        self.po_seq = 0
        # Injected effects on this platform's POs and at its hub.
        self.po_ignored = np.zeros(K, dtype=bool)
        self.slot_missed = np.zeros(K, dtype=bool)
        self.reject_share = np.zeros(K)
        self.reject_reason: list[str | None] = [None] * K
        self.ship_share = np.ones(K)  # share of each PO the brand ships to this hub


class World:
    def __init__(self, scenario: Scenario, conn: psycopg.Connection):
        self.sc = scenario
        self.conn = conn
        self.env = simpy.Environment()
        self.skus = C.SKUS
        K = len(self.skus)

        # Platforms and their stores, stacked in config order (SwiftCart first).
        self.platforms: dict[str, Platform] = {}
        stores: list[C.StoreSpec] = []
        for code in scenario.platforms:
            spec = C.PLATFORMS[code]
            self.platforms[code] = Platform(spec, len(stores), scenario.seed, K)
            stores += spec.stores
        self.stores = stores
        self.default_platform = scenario.platforms[0]
        self.store_platform = [p.code for p in self.platforms.values() for _ in p.spec.stores]
        S = len(self.stores)
        first = self.platforms[self.default_platform]
        # Kept for callers that predate platforms: the first platform's streams.
        self.rng, self.ads_rng, self.qc_rng = first.rng, first.ads_rng, first.qc_rng

        # Demand and policy.
        factor = np.array([s.demand_factor for s in self.stores])
        base = np.array([k.base_hourly for k in self.skus])
        self.lam = np.outer(factor, base)  # mean units per hour, (S, K)
        self.city_daily = self.lam.sum(axis=0) * 24  # every platform: what the brand supplies
        self.price = np.array([k.mrp for k in self.skus]) * C.SELLING_PRICE_FACTOR
        self.case = np.array([k.case_size for k in self.skus])
        self.base_rop = np.zeros((S, K), dtype=np.int64)
        self.base_target = np.zeros((S, K), dtype=np.int64)
        for p in self.platforms.values():
            p.city_daily = self.lam[p.sl].sum(axis=0) * 24
            self.base_rop[p.sl], self.base_target[p.sl] = _store_policy(self.lam[p.sl], p.spec)
        self.rop, self.target = self.base_rop.copy(), self.base_target.copy()

        # Stock (physical) and in-transit units. ghost = units the platform reports but that
        # are not really there (phantom stock).
        self.stock = self.target.copy()
        self.ghost = np.zeros((S, K), dtype=np.int64)
        self.transit_store = np.zeros((S, K), dtype=np.int64)
        for p in self.platforms.values():
            p.wh = np.round(p.city_daily * p.spec.start_hub_days).astype(np.int64)
        self.brand = np.round(self.city_daily * C.START_BRAND_WH_DAYS).astype(np.int64)
        self.brand_alt = np.round(self.city_daily * C.START_BRAND_ALT_WH_DAYS).astype(np.int64)
        self.transit_brand = np.zeros(K, dtype=np.int64)

        # Ledger for the conservation check.
        self.start_total = self.total_units()
        self.produced = np.zeros(K, dtype=np.int64)
        self.sold = np.zeros(K, dtype=np.int64)
        self.rejected = np.zeros(K, dtype=np.int64)
        self.removed = np.zeros(K, dtype=np.int64)  # shrinkage, stock written down

        # Injected effects (store-level ones here; hub and PO ones on each Platform).
        self.listing = np.full((S, K), LISTED, dtype=np.int8)
        self.demand_mult = np.ones((S, K))
        self.dispatch_stalled = np.zeros((S, K), dtype=bool)
        self.production_halted = np.zeros(K, dtype=bool)

        # Ads.
        daily_budget = self.lam * 24 * self.price * C.AD_BUDGET_SHARE
        self.ad_budget = np.clip(np.round(daily_budget), C.AD_BUDGET_MIN, C.AD_BUDGET_MAX)
        self.ads_active = np.ones((S, K), dtype=bool)

        self.pos: list[PurchaseOrder] = []
        self._seq = {"batch": 0}
        self._buf: dict[str, list[tuple]] = {
            "store_hourly": [],
            "warehouse_hourly": [],
            "ad_hourly": [],
            "platform_transfers": [],
            "truth.demand_hourly": [],
        }

        self._insert_static()
        for i, inj in enumerate(scenario.injections):
            self.env.process(self._injection(inj, self.injection_ids[i]))
        self.env.process(self._every_hour(P_PLATFORM, self._platform))
        self.env.process(self._every_hour(P_BRAND, self._brand))
        self.env.process(self._every_hour(P_DEMAND, self._demand_ads_record))

    # ------------------------------------------------------------ platforms

    def platform(self, code: str | None = None) -> Platform:
        """A platform of this run by code (the run's first platform when code is None)."""
        code = code or self.default_platform
        if code not in self.platforms:
            raise KeyError(f"platform {code!r} is not in this run")
        return self.platforms[code]

    @property
    def wh(self) -> np.ndarray:
        """The first platform's mother hub stock (SwiftCart's in every pre-Minuto scenario)."""
        return self.platform().wh

    def platform_of(self, store_code: str) -> str | None:
        i = self.store_index.get(store_code)
        return None if i is None else self.store_platform[i]

    def hub_platform(self, wh_code: str) -> Platform | None:
        return next((p for p in self.platforms.values() if p.spec.hub.code == wh_code), None)

    def _inj_platforms(self, inj: Injection) -> list[Platform]:
        if inj.platform == ALL_PLATFORMS:
            return list(self.platforms.values())
        return [self.platforms[inj.platform]]

    # ------------------------------------------------------------------ clock

    @property
    def hour(self) -> int:
        """Hours fully simulated so far (the clock rests on whole hours between steps)."""
        return int(self.env.now)

    def ts(self, h: float) -> datetime:
        return self.sc.start + timedelta(hours=int(h))

    def hour_of_day(self, h: int) -> int:
        return self.ts(h).hour

    def step(self, hours: int = 1) -> None:
        """Simulate the next `hours` hours and write them to the database."""
        until = min(self.hour + hours, self.sc.hours)
        if until > self.hour:
            self.env.run(until=until)
        self.flush()

    def run(self) -> None:
        self.step(self.sc.hours - self.hour)

    @property
    def done(self) -> bool:
        return self.hour >= self.sc.hours

    def _every_hour(self, offset: float, fn):
        yield self.env.timeout(offset)
        while True:
            fn(int(self.env.now))
            yield self.env.timeout(1)

    # ------------------------------------------------------------- injections

    def _injection(self, inj: Injection, injection_id: int):
        yield self.env.timeout(inj.start_hour + P_INJECT - self.env.now)
        self._apply(inj, on=True)
        yield self.env.timeout(inj.duration_hours)
        self._apply(inj, on=False)

    def _apply(self, inj: Injection, on: bool) -> None:
        h = int(self.env.now)
        s_idx = self._inj_store_idx(inj)
        k_idx = [self.sku_index[c] for c in inj.skus]
        grid = np.ix_(s_idx, k_idx)
        p = inj.params
        plats = self._inj_platforms(inj)

        match inj.cause:
            case "short_shipment" if inj.platform == ALL_PLATFORMS or len(self.platforms) == 1:
                for k in k_idx:  # brand-wide: a production shortfall hits every platform
                    self.production_halted[k] = on
                    if on:  # most of the brand's stock is gone (production shortfall)
                        keep = int(p.get("brand_stock_days", 0.3) * self.city_daily[k])
                        cut = max(0, int(self.brand[k]) - keep)
                        self.brand[k] -= cut
                        self.removed[k] += cut
                        if "alt_stock_days" in p:  # the Chennai DC is short too
                            keep = int(p["alt_stock_days"] * self.city_daily[k])
                            cut = max(0, int(self.brand_alt[k]) - keep)
                            self.brand_alt[k] -= cut
                            self.removed[k] += cut
            case "short_shipment":  # aimed at one platform: its POs ship short
                share = float(p.get("ship_share", DEFAULT_SHIP_SHARE))
                for pl in plats:
                    pl.ship_share[k_idx] = share if on else 1.0
            case "po_problem":
                for pl in plats:
                    target = pl.po_ignored if inj.variant == "unfilled" else pl.slot_missed
                    target[k_idx] = on
            case "platform_not_moving" if inj.variant == "low_reorder":
                f = float(p.get("factor", 0.25))
                if on:
                    rop = np.maximum(1, np.floor(self.base_rop[grid] * f)).astype(np.int64)
                    tgt = np.maximum(rop + 1, np.floor(self.base_target[grid] * f))
                    self.rop[grid], self.target[grid] = rop, tgt.astype(np.int64)
                else:
                    self.rop[grid], self.target[grid] = self.base_rop[grid], self.base_target[grid]
                self._insert_reorder_levels(h, s_idx, k_idx, "platform")
            case "platform_not_moving":  # dispatch_stalled
                self.dispatch_stalled[grid] = on
            case "demand_spike":
                self.demand_mult[grid] = float(p.get("multiplier", 4.0)) if on else 1.0
            case "listing_problem" if inj.variant == "phantom":
                if on:  # units vanish physically but stay in the platform's count
                    self.ghost[grid] += self.stock[grid]
                    for k in k_idx:
                        self.removed[k] += int(self.stock[s_idx, k].sum())
                    self.stock[grid] = 0
                else:  # cycle count corrects the platform's number
                    self.ghost[grid] = 0
            case "listing_problem":
                code = DELISTED if inj.variant == "delisted" else NOT_SERVICEABLE
                self.listing[grid] = code if on else LISTED
                self._insert_listings(h, s_idx, k_idx)
            case "warehouse_rejection":
                for pl in plats:
                    pl.reject_share[k_idx] = float(p.get("reject_share", 1.0)) if on else 0.0
                    for k in k_idx:
                        pl.reject_reason[k] = inj.variant if on else None

    def _store_idx(self, stores) -> list[int]:
        if stores == "all":
            return list(range(len(self.stores)))
        return [self.store_index[c] for c in stores]

    def _inj_store_idx(self, inj: Injection) -> list[int]:
        if inj.stores != "all":
            return self._store_idx(inj.stores)
        return [i for pl in self._inj_platforms(inj) for i in pl.idx]

    # --------------------------------------------------------------- platform

    def _platform(self, h: int) -> None:
        hod = self.hour_of_day(h)
        for p in self.platforms.values():
            if hod in p.spec.store_cycle_hours:
                self._refill_stores(p, h)
            if hod == p.spec.po_hour:
                self._raise_pos(p, h)

    def _refill_stores(self, p: Platform, h: int, only: list[int] | None = None) -> None:
        sl = p.sl
        reported = self.stock[sl] + self.ghost[sl]
        need = np.where(
            reported <= self.rop[sl], self.target[sl] - reported - self.transit_store[sl], 0
        )
        need = need.clip(min=0)
        arrive = h + p.spec.store_lead_hours
        stalled = self.dispatch_stalled[sl]
        for k in range(len(self.skus)) if only is None else only:
            total = int(need[:, k].sum())
            if total == 0:
                continue
            if total <= p.wh[k]:
                send = need[:, k].copy()
            else:  # not enough at the mother hub: share it out
                send = np.floor(need[:, k] * (p.wh[k] / total)).astype(np.int64)
            send[stalled[:, k]] = 0
            for j in np.nonzero(need[:, k])[0]:
                s = sl.start + int(j)
                qty = int(send[j])
                note = None
                if stalled[j, k]:
                    note = "not dispatched"
                elif qty < need[j, k]:
                    note = "short: mother hub stock low"
                self._buf["platform_transfers"].append(
                    (
                        self.run_id,
                        self.wh_ids[p.code],
                        self.store_ids[s],
                        self.sku_ids[k],
                        int(need[j, k]),
                        qty,
                        self.ts(h),
                        self.ts(arrive),
                        note,
                    )
                )
                if qty:
                    p.wh[k] -= qty
                    self.transit_store[s, k] += qty
                    self.env.process(self._store_arrival(s, k, qty, arrive))

    def _store_arrival(self, s: int, k: int, qty: int, at_h: int):
        yield self.env.timeout(at_h + P_ARRIVE - self.env.now)
        self.transit_store[s, k] -= qty
        self.stock[s, k] += qty

    def _raise_pos(self, p: Platform, h: int) -> None:
        spec = p.spec
        for k in range(len(self.skus)):
            open_qty = sum(
                po.qty for po in self.pos if po.k == k and not po.closed and po.platform == p.code
            )
            position = p.wh[k] + open_qty
            daily = p.city_daily[k]
            if position >= spec.po_trigger_days * daily:
                continue
            qty = int(math.ceil((spec.po_order_up_to_days * daily - position) / self.case[k]))
            qty *= int(self.case[k])
            p.po_seq += 1
            number = f"{spec.po_prefix}PO-{p.po_seq:05d}"
            po_id = self._one(
                "insert into purchase_orders (run_id, po_number, warehouse_id, sku_id, qty,"
                " raised_at, expires_at, platform) values (%s,%s,%s,%s,%s,%s,%s,%s) returning id",
                (
                    self.run_id,
                    number,
                    self.wh_ids[p.code],
                    self.sku_ids[k],
                    qty,
                    self.ts(h),
                    self.ts(h + spec.po_expiry_hours),
                    p.code,
                ),
            )
            self.pos.append(
                PurchaseOrder(po_id, number, k, qty, h, platform=p.code,
                              expiry_hours=spec.po_expiry_hours)
            )  # fmt: skip
            self._po_event(po_id, h, "raised")

    # ------------------------------------------------------------------ brand

    def _brand(self, h: int) -> None:
        if self.hour_of_day(h) == C.BRAND_PRODUCTION_HOUR:
            made = np.where(
                self.production_halted, 0, np.round(self.city_daily * C.BRAND_PRODUCTION_DAYS)
            )
            self.brand += made.astype(np.int64)
            self.produced += made.astype(np.int64)
        for po in self.pos:
            if po.closed or po.confirmed:
                continue
            p = self.platforms[po.platform]
            if h >= po.expires_h:
                po.closed = True
                self._po_event(po.id, h, "expired", "not confirmed by the brand")
            elif h >= po.raised_h + C.PO_CONFIRM_HOURS and not p.po_ignored[po.k]:
                po.confirmed = True
                self._po_event(po.id, h, "confirmed")
                slot_h = self._next_slot(p, h + p.spec.slot_min_notice_hours)
                slot_id = self._book_slot(p, po, h, slot_h)
                self.env.process(self._shipment(p, po, slot_id, slot_h))

    def _next_slot(self, p: Platform, earliest_h: int) -> int:
        h = earliest_h
        while self.hour_of_day(h) not in p.spec.slot_start_hours:
            h += 1
        return h

    def _book_slot(self, p: Platform, po: PurchaseOrder, h: int, slot_h: int) -> int:
        return self._one(
            "insert into delivery_slots (run_id, po_id, warehouse_id, slot_start, slot_end,"
            " booked_at) values (%s,%s,%s,%s,%s,%s) returning id",
            (
                self.run_id,
                po.id,
                self.wh_ids[p.code],
                self.ts(slot_h),
                self.ts(slot_h + p.spec.slot_length_hours),
                self.ts(h),
            ),
        )

    def _shipment(self, p: Platform, po: PurchaseOrder, slot_id: int, slot_h: int):
        k = po.k
        dispatch_h = slot_h - p.spec.dispatch_before_slot_hours
        yield self.env.timeout(dispatch_h + P_BRAND - self.env.now)

        want = po.qty if p.ship_share[k] >= 1.0 else int(po.qty * p.ship_share[k])
        qty = int(min(want, self.brand[k]))
        if qty <= 0:
            po.closed = True
            self._po_event(po.id, dispatch_h, "dispatch_failed", "no stock at brand DC")
            return
        batch_id = self._insert_batch(k, dispatch_h, qty, p=p)
        ship_id = self._one(
            "insert into shipments (run_id, po_id, from_warehouse_id, to_warehouse_id, batch_id,"
            " slot_id, qty_ordered, qty_shipped, dispatched_at, expected_at)"
            " values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id",
            (
                self.run_id,
                po.id,
                self.wh_ids["brand"],
                self.wh_ids[p.code],
                batch_id,
                slot_id,
                po.qty,
                qty,
                self.ts(dispatch_h),
                self.ts(slot_h),
            ),
        )
        note = None if qty == po.qty else f"shipped {qty} of {po.qty} units"
        self._po_event(po.id, dispatch_h, "dispatched", note)
        self.brand[k] -= qty
        self.transit_brand[k] += qty

        while p.slot_missed[k]:  # truck arrives after the slot closes
            missed_h = slot_h + p.spec.slot_length_hours + 2
            yield self.env.timeout(missed_h + P_ARRIVE - self.env.now)
            self._po_event(po.id, missed_h, "slot_missed", "truck arrived after slot closed")
            slot_h = self._next_slot(p, slot_h + p.spec.slot_rebook_delay_hours)
            self._book_slot(p, po, missed_h, slot_h)
            self._po_event(po.id, missed_h, "slot_rebooked")
        yield self.env.timeout(slot_h + P_ARRIVE - self.env.now)
        self._receive(po, ship_id, qty, slot_h)

    def _receive(self, po: PurchaseOrder, ship_id: int, qty: int, slot_h: int, fresh=False) -> None:
        """A shipment reaches the platform's mother hub: quality check, then into stock.

        fresh: a replacement batch the brand has checked, so an injected rejection does not apply.
        """
        k = po.k
        p = self.platforms[po.platform]
        share, reason = (0.0, None) if fresh else (p.reject_share[k], p.reject_reason[k])
        if share == 0 and p.qc_rng.random() < C.QC_NORMAL_DAMAGE_PROB:
            share, reason = p.qc_rng.uniform(*C.QC_NORMAL_DAMAGE_SHARE), "damaged"
        rejected = int(round(qty * share))
        accepted = qty - rejected
        self.conn.execute(
            "insert into qc_inspections (run_id, shipment_id, ts, accepted_qty, rejected_qty,"
            " reason) values (%s,%s,%s,%s,%s,%s)",
            (
                self.run_id,
                ship_id,
                self.ts(slot_h),
                accepted,
                rejected,
                reason if rejected else None,
            ),
        )
        self.transit_brand[k] -= qty
        p.wh[k] += accepted
        self.rejected[k] += rejected
        po.closed = True
        full = accepted == po.qty
        note = None if full else f"accepted {accepted} of {po.qty} units"
        self._po_event(po.id, slot_h, "delivered" if full else "partially_delivered", note)

    def _insert_batch(
        self, k: int, h: int, units: int, wh: str = "brand", fresh=False, p: Platform | None = None
    ) -> int:
        """A batch the brand ships to platform p's hub (p's QC stream dates it)."""
        p = p or self.platform()
        sku = self.skus[k]
        if p.reject_reason[k] == "short_shelf_life" and not fresh:
            age_share = p.qc_rng.uniform(0.65, 0.8)
        else:
            age_share = p.qc_rng.uniform(0.03, 0.15)
        day = self.ts(h).date()
        mfg = day - timedelta(days=int(round(sku.shelf_life_days * age_share)))
        self._seq["batch"] += 1
        code = f"TF{day:%y%m%d}-{k:02d}-{self._seq['batch']:04d}"
        return self._one(
            "insert into batches (run_id, warehouse_id, sku_id, batch_code, mfg_date, expiry_date,"
            " units) values (%s,%s,%s,%s,%s,%s,%s) returning id",
            (
                self.run_id,
                self.wh_ids[wh],
                self.sku_ids[k],
                code,
                mfg,
                mfg + timedelta(days=sku.shelf_life_days),
                units,
            ),
        )

    def _po_event(self, po_id: int, h: int, event: str, note: str | None = None) -> None:
        self.conn.execute(
            "insert into po_events (run_id, po_id, ts, event, note) values (%s,%s,%s,%s,%s)",
            (self.run_id, po_id, self.ts(h), event, note),
        )

    # ------------------------------------------------------ demand, ads, record

    def _demand_ads_record(self, h: int) -> None:
        hod = self.hour_of_day(h)
        weekend = C.WEEKEND_FACTOR if self.ts(h).weekday() >= 5 else 1.0
        lam = self.lam * C.HOURLY_PROFILE[hod] * weekend * self.demand_mult
        # Each platform's customers draw from that platform's own stream.
        demand = np.zeros(lam.shape, dtype=np.int64)
        for p in self.platforms.values():
            demand[p.sl] = p.rng.poisson(lam[p.sl])

        reported = self.stock + self.ghost
        visible = (self.listing == LISTED) & (reported > 0)
        sold = np.where(visible, np.minimum(demand, self.stock), 0)
        cancelled = np.where(visible & (self.ghost > 0), demand - sold, 0)
        self.stock -= sold
        self.sold += sold.sum(axis=0)

        spend = np.zeros(lam.shape)
        clicks = np.zeros(lam.shape, dtype=np.int64)
        attributed = np.zeros(lam.shape, dtype=np.int64)
        for p in self.platforms.values():
            sl = p.sl
            noise = p.ads_rng.lognormal(0, 0.15, lam[sl].shape)
            spend[sl] = np.where(
                self.ads_active[sl], self.ad_budget[sl] / 24 * C.HOURLY_PROFILE[hod] * noise, 0.0
            )
            clicks[sl] = p.ads_rng.poisson(spend[sl] / C.AD_CPC)
            attributed[sl] = p.ads_rng.binomial(sold[sl], C.AD_ATTRIBUTED_SHARE)

        ts = self.ts(h)
        reported = self.stock + self.ghost
        available = (self.listing == LISTED) & (reported > 0)
        sh, ah, td = (
            self._buf["store_hourly"],
            self._buf["ad_hourly"],
            self._buf["truth.demand_hourly"],
        )
        for s, sid in enumerate(self.store_ids):
            for k, kid in enumerate(self.sku_ids):
                n = int(sold[s, k])
                sh.append(
                    (
                        self.run_id,
                        sid,
                        kid,
                        ts,
                        int(reported[s, k]),
                        bool(available[s, k]),
                        n,
                        int(cancelled[s, k]),
                        round(n * self.price[k], 2),
                    )
                )
                ah.append(
                    (
                        self.run_id,
                        self.campaign_ids[s][k],
                        ts,
                        round(float(spend[s, k]), 2),
                        int(clicks[s, k]),
                        int(attributed[s, k]),
                    )
                )
                td.append((self.run_id, sid, kid, ts, int(demand[s, k]), n, int(demand[s, k]) - n))
        wh = self._buf["warehouse_hourly"]
        hubs = [(p.code, p.wh) for p in self.platforms.values()]
        for key, arr in (*hubs, ("brand", self.brand), ("brand_alt", self.brand_alt)):
            for k, kid in enumerate(self.sku_ids):
                wh.append((self.run_id, self.wh_ids[key], kid, ts, int(arr[k])))

    # -------------------------------------------------------------- actions

    def set_ads(self, store_codes, sku_codes, active: bool, actor: str) -> list[int]:
        """Pause or resume ads for stores x SKUs from the next hour. Returns event row ids."""
        s_idx = self._store_idx(store_codes)
        k_idx = [self.sku_index[c] for c in sku_codes]
        ids = []
        for s in s_idx:
            for k in k_idx:
                if self.ads_active[s, k] == active:
                    continue
                self.ads_active[s, k] = active
                ids.append(
                    self._one(
                        "insert into ad_status_events (run_id, campaign_id, ts, status, actor)"
                        " values (%s,%s,%s,%s,%s) returning id",
                        (
                            self.run_id,
                            self.campaign_ids[s][k],
                            self.ts(self.hour),
                            "active" if active else "paused",
                            actor,
                        ),
                    )
                )
        self.conn.commit()
        return ids

    # ------------------------------------------------------------------ fixes
    # What the brand, the platforms or the logistics partner can do once asked. Agents reach
    # these only through agent/tools.py, which enforces who may call what. `platform` defaults
    # to the run's first platform (SwiftCart), so single-platform callers need not name it.

    def urgent_shipment(
        self,
        sku_code: str,
        qty: int,
        source: str = "brand",
        fresh=False,
        platform: str | None = None,
    ) -> dict:
        """Ship units now from a brand DC to a platform's mother hub, outside the PO cycle.

        source: 'brand' (Bengaluru DC) or 'brand_alt' (Chennai DC, a longer drive).
        fresh: a replacement batch, checked by the brand before it leaves.
        platform: whose hub receives it.
        """
        p = self.platform(platform)
        k = self.sku_index[sku_code]
        stock = self.brand if source == "brand" else self.brand_alt
        qty = int(min(qty, stock[k]))
        if qty <= 0:
            return {"shipped": 0, "reason": "no stock at the source DC"}
        h = self.hour
        arrive_h = h + p.spec.urgent_lead_hours[source]
        p.po_seq += 1
        number = f"{p.spec.po_prefix}UR-{p.po_seq:05d}"
        po_id = self._one(
            "insert into purchase_orders (run_id, po_number, warehouse_id, sku_id, qty,"
            " raised_at, expires_at, platform) values (%s,%s,%s,%s,%s,%s,%s,%s) returning id",
            (
                self.run_id, number, self.wh_ids[p.code], self.sku_ids[k], qty,
                self.ts(h), self.ts(h + p.spec.po_expiry_hours), p.code,
            ),
        )  # fmt: skip
        po = PurchaseOrder(po_id, number, k, qty, h, confirmed=True, platform=p.code,
                           expiry_hours=p.spec.po_expiry_hours)  # fmt: skip
        self.pos.append(po)
        self._po_event(po_id, h, "raised", "urgent order from the brand")
        self._po_event(po_id, h, "confirmed")
        slot_id = self._one(
            "insert into delivery_slots (run_id, po_id, warehouse_id, slot_start, slot_end,"
            " booked_at) values (%s,%s,%s,%s,%s,%s) returning id",
            (
                self.run_id, po_id, self.wh_ids[p.code], self.ts(arrive_h),
                self.ts(arrive_h + p.spec.slot_length_hours), self.ts(h),
            ),
        )  # fmt: skip
        batch_id = self._insert_batch(k, h, qty, source, fresh, p=p)
        ship_id = self._one(
            "insert into shipments (run_id, po_id, from_warehouse_id, to_warehouse_id, batch_id,"
            " slot_id, qty_ordered, qty_shipped, dispatched_at, expected_at)"
            " values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id",
            (
                self.run_id, po_id, self.wh_ids[source], self.wh_ids[p.code], batch_id,
                slot_id, qty, qty, self.ts(h), self.ts(arrive_h),
            ),
        )  # fmt: skip
        self._po_event(po_id, h, "dispatched", "urgent")
        stock[k] -= qty
        self.transit_brand[k] += qty

        def arrive():
            yield self.env.timeout(arrive_h + P_ARRIVE - self.env.now)
            self._receive(po, ship_id, qty, arrive_h, fresh)

        self.env.process(arrive())
        self.conn.commit()
        out = {"shipped": qty, "po_number": number, "shipment_id": ship_id,
               "arrives_at": self.ts(arrive_h).isoformat()}  # fmt: skip
        if len(self.platforms) > 1:
            out["hub"] = p.spec.hub.code
        return out

    def confirm_pos(self, sku_code: str, platform: str | None = None) -> int:
        """The brand's order desk starts confirming this SKU's POs from a platform again.
        Returns the platform's open, unconfirmed POs for it."""
        p = self.platform(platform)
        k = self.sku_index[sku_code]
        p.po_ignored[k] = False
        return sum(
            1
            for po in self.pos
            if po.k == k and po.platform == p.code and not po.closed and not po.confirmed
        )

    def fix_delivery_slots(self, sku_code: str, platform: str | None = None) -> None:
        """The logistics partner runs this SKU's trucks to a platform's hub on time from now on."""
        self.platform(platform).slot_missed[self.sku_index[sku_code]] = False

    def fix_quality(self, sku_code: str, platform: str | None = None) -> None:
        """The brand fixes the batch problem; new batches pass this platform hub's QC."""
        p = self.platform(platform)
        k = self.sku_index[sku_code]
        p.reject_share[k], p.reject_reason[k] = 0.0, None

    def restore_reorder_levels(self, store_codes, sku_codes) -> int:
        """The platform puts reorder levels back to their normal size. Returns rows changed."""
        s_idx = self._store_idx(store_codes)
        k_idx = [self.sku_index[c] for c in sku_codes]
        grid = np.ix_(s_idx, k_idx)
        changed = int((self.rop[grid] != self.base_rop[grid]).sum())
        if changed:
            self.rop[grid], self.target[grid] = self.base_rop[grid], self.base_target[grid]
            self._insert_reorder_levels(self.hour, s_idx, k_idx, "platform")
            self.conn.commit()
        return changed

    def resume_dispatch(self, store_codes, sku_codes) -> int:
        s_idx = self._store_idx(store_codes)
        grid = np.ix_(s_idx, [self.sku_index[c] for c in sku_codes])
        changed = int(self.dispatch_stalled[grid].sum())
        self.dispatch_stalled[grid] = False
        return changed

    def relist(self, store_codes, sku_codes) -> int:
        s_idx = self._store_idx(store_codes)
        k_idx = [self.sku_index[c] for c in sku_codes]
        off = [(s, k) for s in s_idx for k in k_idx if self.listing[s, k] != LISTED]
        for s, k in off:
            self.listing[s, k] = LISTED
            self._insert_listings(self.hour, [s], [k])
        self.conn.commit()
        return len(off)

    def cycle_count(self, store_codes, sku_codes) -> int:
        """The platform counts the shelves and corrects phantom stock to what is really there."""
        grid = np.ix_(self._store_idx(store_codes), [self.sku_index[c] for c in sku_codes])
        changed = int((self.ghost[grid] > 0).sum())
        self.ghost[grid] = 0
        return changed

    def extra_refill(self, sku_codes, platform: str | None = None) -> None:
        """A platform sends an extra hub-to-store run now for these SKUs."""
        self._refill_stores(
            self.platform(platform), self.hour, [self.sku_index[c] for c in sku_codes]
        )

    # ---------------------------------------------------------- bookkeeping

    def total_units(self) -> np.ndarray:
        """Physical units per SKU everywhere: stores, hubs, brand DCs, in transit."""
        total = self.stock.sum(axis=0) + self.transit_store.sum(axis=0)
        for p in self.platforms.values():
            total = total + p.wh
        return total + self.brand + self.brand_alt + self.transit_brand

    def ledger_gap(self) -> np.ndarray:
        """Zero for every SKU when no units appeared or vanished unaccounted."""
        expected = self.start_total + self.produced - self.sold - self.rejected - self.removed
        return self.total_units() - expected

    # -------------------------------------------------------------- database

    def _one(self, sql: str, params: tuple) -> int:
        return self.conn.execute(sql, params).fetchone()[0]

    def flush(self) -> None:
        cols = {
            "store_hourly": "run_id, store_id, sku_id, ts, stock_units, available, units_sold,"
            " units_cancelled, revenue",
            "warehouse_hourly": "run_id, warehouse_id, sku_id, ts, stock_units",
            "ad_hourly": "run_id, campaign_id, ts, spend, clicks, attributed_units",
            "platform_transfers": "run_id, warehouse_id, store_id, sku_id, requested_qty,"
            " sent_qty, dispatched_at, arrives_at, note",
            "truth.demand_hourly": "run_id, store_id, sku_id, ts, demand, sold, lost",
        }
        with self.conn.cursor() as cur:
            for table, rows in self._buf.items():
                if not rows:
                    continue
                with cur.copy(f"copy {table} ({cols[table]}) from stdin") as cp:
                    for row in rows:
                        cp.write_row(row)
                rows.clear()
            cur.execute(
                "update sim_runs set sim_now = %s where id = %s", (self.ts(self.hour), self.run_id)
            )
        self.conn.commit()

    def _insert_static(self) -> None:
        sc, conn = self.sc, self.conn
        self.run_id = self._one(
            "insert into sim_runs (scenario, seed, starts_at, hours, sim_now)"
            " values (%s,%s,%s,%s,%s) returning id",
            (sc.name, sc.seed, sc.start, sc.hours, sc.start),
        )
        rows = conn.execute(
            "insert into stores (run_id, code, name, area, lat, lng, platform)"
            " select %s, * from unnest(%s::text[], %s::text[], %s::text[], %s::float8[],"
            " %s::float8[], %s::text[]) returning id, code",
            (
                self.run_id,
                *_columns(
                    [
                        (s.code, s.name, s.area, s.lat, s.lng, self.store_platform[i])
                        for i, s in enumerate(self.stores)
                    ]
                ),
            ),
        ).fetchall()
        by_code = {c: i for i, c in rows}
        self.store_ids = [by_code[s.code] for s in self.stores]
        self.store_index = {s.code: i for i, s in enumerate(self.stores)}

        rows = conn.execute(
            "insert into skus (run_id, code, name, category, mrp, shelf_life_days, case_size)"
            " select %s, * from unnest(%s::text[], %s::text[], %s::text[], %s::numeric[],"
            " %s::int[], %s::int[]) returning id, code",
            (
                self.run_id,
                *_columns(
                    [
                        (k.code, k.name, k.category, k.mrp, k.shelf_life_days, k.case_size)
                        for k in self.skus
                    ]
                ),
            ),
        ).fetchall()
        by_code = {c: i for i, c in rows}
        self.sku_ids = [by_code[k.code] for k in self.skus]
        self.sku_index = {k.code: i for i, k in enumerate(self.skus)}

        # Warehouses: the first platform's hub, the brand DCs, then any other platform's hub.
        # wh_ids is keyed by platform code for hubs; "platform" stays the first platform's hub.
        self.wh_ids = {}
        plats = list(self.platforms.values())
        order = [
            (plats[0].code, plats[0].spec.hub, plats[0].code),
            ("brand", C.BRAND_WH, None),
            ("brand_alt", C.BRAND_ALT_WH, None),
            *((p.code, p.spec.hub, p.code) for p in plats[1:]),
        ]
        for key, w, plat in order:
            self.wh_ids[key] = self._one(
                "insert into warehouses (run_id, code, name, city, owner, lat, lng, platform)"
                " values (%s,%s,%s,%s,%s,%s,%s,%s) returning id",
                (self.run_id, w.code, w.name, w.city, w.owner, w.lat, w.lng, plat),
            )
        self.wh_ids["platform"] = self.wh_ids[plats[0].code]
        for p in plats:
            s = p.spec
            rules = {
                "store_cycle_hours": list(s.store_cycle_hours),
                "store_lead_hours": s.store_lead_hours,
                "po_hour": s.po_hour,
                "po_expiry_hours": s.po_expiry_hours,
                "slot_start_hours": list(s.slot_start_hours),
                "slot_length_hours": s.slot_length_hours,
            }
            conn.execute(
                "insert into platforms (run_id, code, name, city, hub_warehouse_id, am_name,"
                " support_name, rules) values (%s,%s,%s,%s,%s,%s,%s,%s)",
                (self.run_id, p.code, p.name, C.CITY, self.wh_ids[p.code], s.am_name,
                 s.support_name, Jsonb(rules)),
            )  # fmt: skip

        S, K = len(self.stores), len(self.skus)
        pairs = [(s, k) for s in range(S) for k in range(K)]
        rows = conn.execute(
            "insert into ad_campaigns (run_id, store_id, sku_id, daily_budget)"
            " select %s, * from unnest(%s::bigint[], %s::bigint[], %s::numeric[])"
            " returning id, store_id, sku_id",
            (
                self.run_id,
                [self.store_ids[s] for s, _ in pairs],
                [self.sku_ids[k] for _, k in pairs],
                [float(self.ad_budget[s, k]) for s, k in pairs],
            ),
        ).fetchall()
        by_pair = {(sid, kid): cid for cid, sid, kid in rows}
        self.campaign_ids = [
            [by_pair[(self.store_ids[s], self.sku_ids[k])] for k in range(K)] for s in range(S)
        ]

        self._insert_reorder_levels(0, list(range(S)), list(range(K)), "platform")

        for inj in sc.injections:
            if inj.cause == "demand_spike" and (name := inj.params.get("event_name")):
                conn.execute(
                    "insert into external_events (run_id, name, kind, area, starts_at, ends_at)"
                    " values (%s,%s,%s,%s,%s,%s)",
                    (
                        self.run_id,
                        name,
                        inj.params.get("event_kind", "other"),
                        C.CITY,
                        self.ts(inj.start_hour),
                        self.ts(inj.end_hour),
                    ),
                )
        self.injection_ids = [
            self._one(
                "insert into truth.injections (run_id, cause, variant, responsible, sku_ids,"
                " store_ids, starts_at, ends_at, params, platform)"
                " values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id",
                (
                    self.run_id,
                    inj.cause,
                    inj.variant,
                    inj.responsible,
                    [self.sku_ids[self.sku_index[c]] for c in inj.skus],
                    [self.store_ids[s] for s in self._inj_store_idx(inj)],
                    self.ts(inj.start_hour),
                    self.ts(inj.end_hour),
                    Jsonb(inj.params),
                    inj.platform,
                ),
            )
            for inj in sc.injections
        ]
        conn.commit()

    def _insert_reorder_levels(self, h: int, s_idx, k_idx, set_by: str) -> None:
        pairs = [(s, k) for s in s_idx for k in k_idx]
        self.conn.execute(
            "insert into reorder_levels (run_id, store_id, sku_id, ts, reorder_level, target_level,"
            " set_by) select %s, *, %s from unnest(%s::bigint[], %s::bigint[], %s::timestamptz[],"
            " %s::int[], %s::int[])",
            (
                self.run_id,
                set_by,
                [self.store_ids[s] for s, _ in pairs],
                [self.sku_ids[k] for _, k in pairs],
                [self.ts(h)] * len(pairs),
                [int(self.rop[s, k]) for s, k in pairs],
                [int(self.target[s, k]) for s, k in pairs],
            ),
        )

    def _insert_listings(self, h: int, s_idx, k_idx) -> None:
        for s in s_idx:
            for k in k_idx:
                self.conn.execute(
                    "insert into listings (run_id, store_id, sku_id, ts, status)"
                    " values (%s,%s,%s,%s,%s)",
                    (
                        self.run_id,
                        self.store_ids[s],
                        self.sku_ids[k],
                        self.ts(h),
                        LISTING_NAME[int(self.listing[s, k])],
                    ),
                )


def _columns(rows: list[tuple]) -> list[list]:
    """Rows to per-column lists, for insert ... select from unnest(...)."""
    return [list(col) for col in zip(*rows, strict=True)]


def _store_policy(
    lam: np.ndarray, spec: C.PlatformSpec = C.SWIFTCART
) -> tuple[np.ndarray, np.ndarray]:
    """Reorder level and target per store and SKU, sized so normal demand rarely runs out.

    The reorder level covers the busiest stretch between a refill check and the next truck
    (cycle gap + lead time) with a weekend allowance and `reorder_safety_z` standard deviations
    of noise (SwiftCart three, leaner Minuto fewer).
    """
    window = spec.store_cycle_gap + spec.store_lead_hours
    prof = np.concatenate([C.HOURLY_PROFILE, C.HOURLY_PROFILE])
    peak = max(prof[i : i + window].sum() for i in range(24))
    m = lam * peak * C.WEEKEND_FACTOR
    rop = np.ceil(m + spec.reorder_safety_z * np.sqrt(m)).astype(np.int64) + 1
    target = rop + np.ceil(lam * spec.store_cycle_gap * spec.target_cycle_cover).astype(np.int64)
    return rop, target + 2
