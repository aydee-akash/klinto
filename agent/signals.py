"""Evidence gathering for one case: plain Python over the world's public tables (never `truth`).

Every signal carries the exact rows it was read from, so any claim built on it can be linked
to a data row. The rule classifier and the LLM Investigator both work from these signals.

Signals, and the cause each points to:

- hub_low               the platform mother hub is (nearly) empty for this SKU  -> look upstream
- short_transfers       store refills cut because the hub ran short
- short_shipment        brand shipments arrived below the PO quantity, or failed for lack of stock
- po_unconfirmed        purchase orders the brand let expire or left unconfirmed
- slot_missed           trucks that missed their warehouse delivery slot
- qc_rejected           shipments rejected at the platform warehouse (with the reason)
- stalled_dispatch      the hub had stock but did not send it to these stores
- reorder_low           a store's reorder level is far below its expected demand, or was cut
- listing_off           delisted or not serviceable in these stores
- phantom_stock         the app shows stock but orders get cancelled
- demand_above_forecast city sales far above the forecast; plus public events at the time

A case is about one SKU on one platform, so every signal reads that platform's rows only: its
mother hub, the POs, slots, shipments and QC at that hub, its stores' sales and forecasts.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta

import psycopg

from agent.platforms import run_platforms

LOOKBACK_HOURS = 96  # how far before the case opened to look for causes
HUB_LOW_DAYS = 0.6  # hub stock below this many days of city sales counts as nearly empty
QC_REJECT_SHARE = 0.2  # normal transit damage is 1-3%
REORDER_COVER = 0.6  # reorder level below this share of the busiest 10 hours of demand
REORDER_CUT = 0.7  # or cut to below this share of its previous value
SPIKE_RATIO = 1.8  # city sales against the forecast, over SPIKE_HOURS hours
SPIKE_HOURS = 3
SPIKE_Z = 4.0  # and this many Poisson standard deviations above it
MAX_ROWS = 6  # evidence rows kept per signal
PO_OVERDUE_HOURS = 8  # the brand usually confirms a PO within 2 hours

# Tables an evidence row may point at (also the whitelist for the existence check).
EVIDENCE_TABLES = (
    "alerts", "store_hourly", "warehouse_hourly", "platform_transfers", "purchase_orders",
    "po_events", "shipments", "qc_inspections", "batches", "reorder_levels", "listings",
    "external_events", "forecasts", "ad_hourly", "delivery_slots",
    "findings",  # an earlier case's finding, cited when a cause repeats (agent/learn.py)
)  # fmt: skip


@dataclass
class Evidence:
    table: str
    row_id: int
    claim: str


@dataclass
class Signal:
    name: str
    present: bool
    detail: str
    value: float | None = None
    evidence: list[Evidence] = field(default_factory=list)
    strength: float | None = None  # demand: Poisson standard deviations above the forecast


@dataclass
class CaseFacts:
    case_id: int
    run_id: int
    sku_id: int
    sku_code: str
    sku_name: str
    city: str
    opened_at: datetime
    now: datetime
    store_ids: list[int]
    store_names: dict[int, str]
    alert_kinds: dict[str, int]
    signals: dict[str, Signal]
    platform: str = "swiftcart"
    platform_name: str = "SwiftCart"
    hub_code: str = ""
    platforms_in_run: int = 1

    def to_dict(self) -> dict:
        d = asdict(self)
        d["opened_at"] = self.opened_at.isoformat()
        d["now"] = self.now.isoformat()
        d["store_names"] = {str(k): v for k, v in self.store_names.items()}
        return d

    def evidence_rows(self) -> list[Evidence]:
        return [e for s in self.signals.values() for e in s.evidence]


def _rows(conn: psycopg.Connection, sql: str, params: dict) -> list[dict]:
    cur = conn.execute(sql, params)
    cols = [c.name for c in cur.description]
    return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


def _t(ts: datetime) -> str:
    return f"{ts:%a %d %b %H:%M}"


def _life_left(r: dict) -> float:
    total = (r["expiry_date"] - r["mfg_date"]).days
    return max(0.0, (r["expiry_date"] - r["ts"].date()).days / max(1, total))


def gather(conn: psycopg.Connection, case_id: int, now: datetime) -> CaseFacts:
    case = _rows(
        conn,
        """
        select c.id, c.run_id, c.sku_id, c.city, c.opened_at, c.platform, k.code, k.name
        from cases c join skus k on k.id = c.sku_id where c.id = %(case)s
        """,
        {"case": case_id},
    )[0]
    run, sku = case["run_id"], case["sku_id"]
    plats = run_platforms(conn, run)
    plat = plats.get(case["platform"]) or next(iter(plats.values()))
    alerts = _rows(
        conn,
        """
        select a.id, a.store_id, a.kind, a.ts, a.stock_units, s.area
        from alerts a join stores s on s.id = a.store_id
        where a.case_id = %(case)s and a.ts <= %(now)s order by a.ts
        """,
        {"case": case_id, "now": now},
    )
    stores = sorted({a["store_id"] for a in alerts})
    names = {a["store_id"]: a["area"] for a in alerts}
    kinds: dict[str, int] = {}
    for a in alerts:
        kinds[a["kind"]] = kinds.get(a["kind"], 0) + 1
    p = {
        "run": run,
        "sku": sku,
        "stores": stores,
        "now": now,
        "since": case["opened_at"] - timedelta(hours=LOOKBACK_HOURS),
        "opened": case["opened_at"],
        "hub": plat.hub_id,  # this platform's mother hub
        "pstores": plat.store_ids,  # all of this platform's stores
        "multi": len(plats) > 1,
    }

    daily = _city_daily_sales(conn, p)
    signals = [
        _hub(conn, p, daily),
        _short_transfers(conn, p, names),
        _short_shipment(conn, p),
        _po_unconfirmed(conn, p),
        _po_events(conn, p, "slot_missed", "slot_missed", "Truck missed the delivery slot"),
        _qc(conn, p),
        _stalled(conn, p, names),
        _reorder(conn, p, names),
        _listing(conn, p, names),
        _phantom(conn, p, names),
        _demand(conn, p),
    ]
    first_alert = alerts[0] if alerts else None
    if first_alert:
        signals[0].evidence.append(
            Evidence(
                "alerts",
                first_alert["id"],
                f"First alert: {first_alert['area']} {first_alert['kind'].replace('_', ' ')}"
                f" at {_t(first_alert['ts'])}",
            )
        )
    return CaseFacts(
        case_id=case_id,
        run_id=run,
        sku_id=sku,
        sku_code=case["code"],
        sku_name=case["name"],
        city=case["city"],
        opened_at=case["opened_at"],
        now=now,
        store_ids=stores,
        store_names=names,
        alert_kinds=kinds,
        signals={s.name: s for s in signals},
        platform=plat.code,
        platform_name=plat.name,
        hub_code=plat.hub_code,
        platforms_in_run=len(plats),
    )


# ------------------------------------------------------------------ signals


def _only_platform(p: dict, col: str) -> str:
    """SQL limiting `col` to the case platform's stores (nothing to add with one platform)."""
    return f" and {col} = any(%(pstores)s)" if p["multi"] else ""


def _only_hub(p: dict, col: str) -> str:
    """SQL limiting a warehouse column to the case platform's hub (with one platform, the only
    platform warehouse there is)."""
    return f" and {col} = %(hub)s" if p["multi"] else ""


def _city_daily_sales(conn, p) -> float:
    r = conn.execute(
        """
        select coalesce(sum(units_sold), 0)::float / greatest(1, count(distinct ts)) * 24
        from store_hourly
        where run_id = %(run)s and sku_id = %(sku)s and ts >= %(since)s and ts < %(opened)s
        """
        + _only_platform(p, "store_id"),
        p,
    ).fetchone()
    return float(r[0] or 0.0)


def _hub(conn, p, daily: float) -> Signal:
    rows = _rows(
        conn,
        """
        select w.id, w.ts, w.stock_units
        from warehouse_hourly w join warehouses x on x.id = w.warehouse_id
        where x.run_id = %(run)s and x.owner = 'platform' and w.sku_id = %(sku)s
          and w.ts >= %(opened)s - interval '24 hours' and w.ts <= %(now)s"""
        + _only_hub(p, "x.id")
        + """
        order by w.stock_units, w.ts
        limit 1
        """,
        p,
    )
    if not rows or daily <= 0:
        return Signal("hub_low", False, "No hub stock rows")
    low = rows[0]
    days = low["stock_units"] / daily
    present = days < HUB_LOW_DAYS
    claim = (
        f"Mother hub held {low['stock_units']} units at {_t(low['ts'])},"
        f" about {days:.1f} days of city sales"
    )
    return Signal(
        "hub_low", present, claim, round(days, 2), [Evidence("warehouse_hourly", low["id"], claim)]
    )


def _short_transfers(conn, p, names) -> Signal:
    rows = _rows(
        conn,
        """
        select id, store_id, requested_qty, sent_qty, dispatched_at
        from platform_transfers
        where run_id = %(run)s and sku_id = %(sku)s and store_id = any(%(stores)s)
          and dispatched_at >= %(since)s and dispatched_at <= %(now)s
          and note like 'short%%'
        order by dispatched_at desc
        """,
        p,
    )
    ev = [
        Evidence(
            "platform_transfers",
            r["id"],
            f"{names[r['store_id']]} asked for {r['requested_qty']}, hub sent {r['sent_qty']}"
            f" on {_t(r['dispatched_at'])}",
        )
        for r in rows[:MAX_ROWS]
    ]
    return Signal(
        "short_transfers",
        bool(rows),
        f"{len(rows)} store refills cut short by the hub",
        len(rows),
        ev,
    )


def _short_shipment(conn, p) -> Signal:
    rows = _rows(
        conn,
        """
        select s.id, s.qty_ordered, s.qty_shipped, s.dispatched_at, o.po_number
        from shipments s join purchase_orders o on o.id = s.po_id
        where s.run_id = %(run)s and o.sku_id = %(sku)s and s.qty_shipped < s.qty_ordered"""
        + _only_hub(p, "o.warehouse_id")
        + """
          and s.dispatched_at >= %(since)s and s.dispatched_at <= %(now)s
        order by s.dispatched_at desc
        """,
        p,
    )
    failed = _rows(
        conn,
        """
        select e.id, e.ts, o.po_number, e.note
        from po_events e join purchase_orders o on o.id = e.po_id
        where e.run_id = %(run)s and o.sku_id = %(sku)s and e.event = 'dispatch_failed'"""
        + _only_hub(p, "o.warehouse_id")
        + """
          and e.ts >= %(since)s and e.ts <= %(now)s
        order by e.ts desc
        """,
        p,
    )
    ev = [
        Evidence(
            "shipments",
            r["id"],
            f"{r['po_number']}: brand shipped {r['qty_shipped']} of {r['qty_ordered']} units"
            f" on {_t(r['dispatched_at'])}",
        )
        for r in rows[:MAX_ROWS]
    ] + [
        Evidence("po_events", r["id"], f"{r['po_number']}: dispatch failed, {r['note']}")
        for r in failed[:MAX_ROWS]
    ]
    n = len(rows) + len(failed)
    return Signal(
        "short_shipment",
        n > 0,
        f"{len(rows)} short shipments and {len(failed)} failed dispatches from the brand",
        n,
        ev,
    )


def _po_events(conn, p, event: str, name: str, label: str) -> Signal:
    rows = _rows(
        conn,
        """
        select e.id, e.ts, o.po_number, o.qty, e.note
        from po_events e join purchase_orders o on o.id = e.po_id
        where e.run_id = %(run)s and o.sku_id = %(sku)s and e.event = %(event)s"""
        + _only_hub(p, "o.warehouse_id")
        + """
          and e.ts >= %(since)s and e.ts <= %(now)s
        order by e.ts desc
        """,
        {**p, "event": event},
    )
    ev = [
        Evidence(
            "po_events", r["id"], f"{label}: {r['po_number']} ({r['qty']} units), {_t(r['ts'])}"
        )
        for r in rows[:MAX_ROWS]
    ]
    return Signal(name, bool(rows), f"{len(rows)} x {label.lower()}", len(rows), ev)


def _po_unconfirmed(conn, p) -> Signal:
    """POs the brand let expire, or has left unconfirmed well past the usual confirmation time."""
    rows = _rows(
        conn,
        """
        select o.id as po_id, o.po_number, o.qty, o.raised_at,
               (select e.id from po_events e where e.po_id = o.id and e.event = 'expired'
                  and e.ts <= %(now)s limit 1) as expired_id,
               (select e.id from po_events e where e.po_id = o.id and e.event = 'raised'
                  limit 1) as raised_id
        from purchase_orders o
        where o.run_id = %(run)s and o.sku_id = %(sku)s"""
        + _only_hub(p, "o.warehouse_id")
        + """
          and o.raised_at >= %(since)s
          and o.raised_at <= %(now)s - make_interval(hours => %(overdue)s)
          and not exists (select 1 from po_events e where e.po_id = o.id
                            and e.event = 'confirmed' and e.ts <= %(now)s)
        order by o.raised_at desc
        """,
        {**p, "overdue": PO_OVERDUE_HOURS},
    )
    ev = []
    for r in rows[:MAX_ROWS]:
        if r["expired_id"]:
            ev.append(
                Evidence(
                    "po_events",
                    r["expired_id"],
                    f"{r['po_number']} ({r['qty']} units, raised {_t(r['raised_at'])})"
                    " expired without the brand confirming it",
                )
            )
        elif r["raised_id"]:
            ev.append(
                Evidence(
                    "po_events",
                    r["raised_id"],
                    f"{r['po_number']} ({r['qty']} units) raised {_t(r['raised_at'])},"
                    " still not confirmed by the brand",
                )
            )
    expired = sum(1 for r in rows if r["expired_id"])
    return Signal(
        "po_unconfirmed",
        bool(rows),
        f"{len(rows)} purchase orders never confirmed by the brand ({expired} expired)",
        len(rows),
        ev,
    )


def _qc(conn, p) -> Signal:
    rows = _rows(
        conn,
        """
        select q.id, q.ts, q.accepted_qty, q.rejected_qty, q.reason, b.id as batch_id,
               b.batch_code, b.mfg_date, b.expiry_date
        from qc_inspections q
        join shipments s on s.id = q.shipment_id
        join batches b on b.id = s.batch_id
        where q.run_id = %(run)s and b.sku_id = %(sku)s and q.rejected_qty > 0"""
        + _only_hub(p, "s.to_warehouse_id")
        + """
          and q.ts >= %(since)s and q.ts <= %(now)s
        order by q.ts desc
        """,
        p,
    )
    bad = [
        r
        for r in rows
        if r["rejected_qty"] / max(1, r["accepted_qty"] + r["rejected_qty"]) >= QC_REJECT_SHARE
    ]
    ev: list[Evidence] = []
    for r in bad[: MAX_ROWS // 2]:
        total = r["accepted_qty"] + r["rejected_qty"]
        reason = (r["reason"] or "").replace("_", " ")
        ev.append(
            Evidence(
                "qc_inspections",
                r["id"],
                f"Warehouse rejected {r['rejected_qty']} of {total} units"
                f" on {_t(r['ts'])}: {reason}",
            )
        )
        ev.append(
            Evidence(
                "batches",
                r["batch_id"],
                f"Batch {r['batch_code']} made {r['mfg_date']}, expires {r['expiry_date']}"
                f" ({_life_left(r):.0%} of shelf life left on arrival)",
            )
        )
    reasons = sorted({r["reason"] for r in bad if r["reason"]})
    return Signal(
        "qc_rejected",
        bool(bad),
        f"{len(bad)} shipments mostly rejected at the platform warehouse"
        + (f" ({', '.join(x.replace('_', ' ') for x in reasons)})" if reasons else ""),
        len(bad),
        ev,
    )


def _stalled(conn, p, names) -> Signal:
    rows = _rows(
        conn,
        """
        select t.id, t.store_id, t.requested_qty, t.dispatched_at,
               (select w.stock_units from warehouse_hourly w
                 where w.warehouse_id = t.warehouse_id and w.sku_id = t.sku_id
                   and w.ts = date_trunc('hour', t.dispatched_at)) as hub_stock
        from platform_transfers t
        where t.run_id = %(run)s and t.sku_id = %(sku)s and t.store_id = any(%(stores)s)
          and t.dispatched_at >= %(since)s and t.dispatched_at <= %(now)s
          and t.note = 'not dispatched'
        order by t.dispatched_at desc
        """,
        p,
    )
    ev = [
        Evidence(
            "platform_transfers",
            r["id"],
            f"{names[r['store_id']]} asked for {r['requested_qty']} units"
            f" on {_t(r['dispatched_at'])};"
            f" nothing was sent although the hub held {r['hub_stock']}",
        )
        for r in rows[:MAX_ROWS]
    ]
    return Signal(
        "stalled_dispatch",
        bool(rows),
        f"{len(rows)} refills not dispatched while the hub had stock",
        len(rows),
        ev,
    )


def _reorder(conn, p, names) -> Signal:
    # Latest reorder level per affected store, the one before it, and the store's expected
    # demand over its busiest 10 hours (from the brand's latest forecast).
    rows = _rows(
        conn,
        """
        with latest as (
          select distinct on (store_id) id, store_id, ts, reorder_level, target_level
          from reorder_levels
          where run_id = %(run)s and sku_id = %(sku)s and store_id = any(%(stores)s)
            and ts <= %(now)s
          order by store_id, ts desc, id desc
        ),
        prev as (
          select distinct on (r.store_id) r.store_id, r.reorder_level as prev_level
          from reorder_levels r join latest l on l.store_id = r.store_id
          where r.run_id = %(run)s and r.sku_id = %(sku)s and (r.ts, r.id) < (l.ts, l.id)
          order by r.store_id, r.ts desc, r.id desc
        ),
        fc as (
          select f.store_id, f.ts, f.units
          from forecasts f
          where f.run_id = %(run)s and f.sku_id = %(sku)s and f.store_id = any(%(stores)s)
            and f.made_at = (select max(made_at) from forecasts
                              where run_id = %(run)s and made_at <= %(now)s)
        ),
        peak as (
          select store_id, max(w) as peak10
          from (select store_id,
                       sum(units) over (partition by store_id order by ts
                                        rows between current row and 9 following) as w
                from fc) x
          group by store_id
        )
        select l.id, l.store_id, l.ts, l.reorder_level, l.target_level,
               p.prev_level, k.peak10
        from latest l left join prev p using (store_id) left join peak k using (store_id)
        """,
        p,
    )
    low = []
    for r in rows:
        cut = r["prev_level"] is not None and r["reorder_level"] < REORDER_CUT * r["prev_level"]
        under = r["peak10"] is not None and r["reorder_level"] < REORDER_COVER * r["peak10"]
        if cut or under:
            low.append((r, cut, under))
    ev = []
    for r, cut, under in low[:MAX_ROWS]:
        bits = []
        if cut:
            bits.append(f"cut from {r['prev_level']}")
        if under:
            bits.append(f"busiest 10 hours need about {r['peak10']:.0f}")
        ev.append(
            Evidence(
                "reorder_levels",
                r["id"],
                f"{names[r['store_id']]}: reorder level {r['reorder_level']}"
                f" (set {_t(r['ts'])}), " + ", ".join(bits),
            )
        )
    return Signal(
        "reorder_low",
        bool(low),
        f"{len(low)} of {len(rows)} affected stores have a reorder level too low for their demand",
        len(low),
        ev,
    )


def _listing(conn, p, names) -> Signal:
    rows = _rows(
        conn,
        """
        select distinct on (store_id) id, store_id, ts, status
        from listings
        where run_id = %(run)s and sku_id = %(sku)s and store_id = any(%(stores)s)
          and ts <= %(now)s
        order by store_id, ts desc, id desc
        """,
        p,
    )
    off = [r for r in rows if r["status"] != "listed"]
    ev = [
        Evidence(
            "listings",
            r["id"],
            f"{names[r['store_id']]}: {r['status'].replace('_', ' ')} since {_t(r['ts'])}",
        )
        for r in off[:MAX_ROWS]
    ]
    statuses = sorted({r["status"] for r in off})
    return Signal(
        "listing_off",
        bool(off),
        f"{len(off)} stores show the product as "
        + (" / ".join(x.replace("_", " ") for x in statuses) or "listed"),
        len(off),
        ev,
    )


def _phantom(conn, p, names) -> Signal:
    rows = _rows(
        conn,
        """
        select distinct on (store_id) id, store_id, ts, stock_units, units_cancelled
        from store_hourly
        where run_id = %(run)s and sku_id = %(sku)s and store_id = any(%(stores)s)
          and ts >= %(opened)s - interval '6 hours' and ts <= %(now)s
          and available and stock_units > 0 and units_cancelled > 0
        order by store_id, units_cancelled desc, ts
        """,
        p,
    )
    ev = [
        Evidence(
            "store_hourly",
            r["id"],
            f"{names[r['store_id']]} showed {r['stock_units']} in stock at {_t(r['ts'])}"
            f" but {r['units_cancelled']} orders were cancelled",
        )
        for r in rows[:MAX_ROWS]
    ]
    return Signal(
        "phantom_stock",
        bool(rows),
        f"{len(rows)} stores show stock that is not there (orders cancelled)",
        len(rows),
        ev,
    )


def _demand(conn, p) -> Signal:
    # City sales per hour against the forecast current at the time, over the hours around the
    # case opening (before shelves emptied, while sales still show demand). The claims then cite
    # the stores that ran furthest above forecast in the peak hour, row by row.
    hours = _rows(
        conn,
        """
        with sold as (
          select ts, sum(units_sold) as sold
          from store_hourly
          where run_id = %(run)s and sku_id = %(sku)s"""
        + _only_platform(p, "store_id")
        + """
            and ts >= %(opened)s - interval '12 hours'
            and ts <= least(%(now)s, %(opened)s + interval '6 hours')
          group by ts
        )
        select s.ts, s.sold, f.units as forecast, f.made_at
        from sold s
        cross join lateral (
          select max(made_at) as made_at from forecasts
          where run_id = %(run)s and made_at <= s.ts
        ) m
        cross join lateral (
          select sum(units) as units, m.made_at from forecasts
          where run_id = %(run)s and sku_id = %(sku)s and made_at = m.made_at and ts = s.ts"""
        + _only_platform(p, "store_id")
        + """
        ) f
        where f.units is not null
        order by s.ts
        """,
        p,
    )
    # Best run of SPIKE_HOURS consecutive hours: ratio of sales to forecast, and how many
    # Poisson standard deviations above the forecast it is (noise at low volumes is large).
    peak, ratio, z = None, None, 0.0
    for i in range(max(0, len(hours) - SPIKE_HOURS + 1)):
        win = hours[i : i + SPIKE_HOURS]
        sold = sum(float(h["sold"]) for h in win)
        fc = sum(float(h["forecast"]) for h in win)
        if fc < 1:
            continue
        zi = (sold - fc) / fc**0.5
        if peak is None or zi > z:
            peak = max(win, key=lambda h: float(h["sold"]) - float(h["forecast"]))
            ratio, z = sold / fc, zi
    events = _rows(
        conn,
        """
        select id, name, kind, area, starts_at, ends_at from external_events
        where run_id = %(run)s and starts_at <= %(now)s
          and ends_at >= %(opened)s - interval '12 hours'
        order by starts_at
        """,
        p,
    )
    ev: list[Evidence] = []
    if peak:
        pk = peak
        top = _rows(
            conn,
            """
            select h.id, h.units_sold, s.area, f.id as fc_id, f.units as fc
            from store_hourly h
            join stores s on s.id = h.store_id
            join forecasts f on f.store_id = h.store_id and f.sku_id = h.sku_id
                            and f.ts = h.ts and f.made_at = %(made)s
            where h.run_id = %(run)s and h.sku_id = %(sku)s and h.ts = %(ts)s
              and h.units_sold > 0"""
            + _only_platform(p, "h.store_id")
            + """
            order by h.units_sold - f.units desc
            limit 2
            """,
            {**p, "made": pk["made_at"], "ts": pk["ts"]},
        )
        for r in top:
            ev.append(
                Evidence(
                    "store_hourly",
                    r["id"],
                    f"{r['area']} sold {r['units_sold']} units in the hour from {_t(pk['ts'])}",
                )
            )
            ev.append(
                Evidence(
                    "forecasts",
                    r["fc_id"],
                    f"{r['area']} was forecast to sell {float(r['fc']):.1f} units in that hour",
                )
            )
    for e in events[:2]:
        ev.append(
            Evidence(
                "external_events",
                e["id"],
                f"{e['name']} ({e['kind']}, {e['area']}),"
                f" {_t(e['starts_at'])} to {_t(e['ends_at'])}",
            )
        )
    present = ratio is not None and ratio >= SPIKE_RATIO and z >= SPIKE_Z
    detail = (
        f"At the peak the city sold {ratio:.1f}x the forecast over {SPIKE_HOURS} hours"
        f" ({z:.0f} standard deviations above it)"
        if ratio is not None
        else "No forecast to compare"
    )
    if events:
        detail += f"; {len(events)} public event(s) at the time"
    return Signal(
        "demand_above_forecast",
        present,
        detail,
        round(ratio, 2) if ratio else None,
        ev,
        round(z, 1) if ratio is not None else None,
    )


def check_evidence(conn: psycopg.Connection, run_id: int, rows: list[Evidence]) -> list[Evidence]:
    """Keep only evidence rows that exist in this run (and in an allowed table)."""
    ok = []
    for e in rows:
        if e.table not in EVIDENCE_TABLES:
            continue
        hit = conn.execute(
            f"select 1 from {e.table} where id = %s and run_id = %s",  # table is whitelisted
            (e.row_id, run_id),
        ).fetchone()
        if hit:
            ok.append(e)
    return ok
