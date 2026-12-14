"""Read-only queries behind the UI.

Platforms (additive fields only): runs list their `platforms`; stores, cases and messages carry
`platform` (cases also `platform_name`); a cause carries `responsible_platform`; the network's
warehouses carry `platform` (null for brand DCs). `platforms()` sums each platform up.

Public tables only: the UI never shows ground truth
"""

from __future__ import annotations

from datetime import datetime, timedelta

import psycopg
from psycopg.rows import dict_row

from agent import learn
from agent.investigator import describe

ACTIVE = ["open", "investigating", "awaiting_approval", "resolving"]
RISK_WINDOW = timedelta(hours=6)


def _all(conn: psycopg.Connection, sql: str, params: tuple | dict = ()) -> list[dict]:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(sql, params).fetchall()


def _one(conn: psycopg.Connection, sql: str, params: tuple | dict = ()) -> dict | None:
    rows = _all(conn, sql, params)
    return rows[0] if rows else None


PLATFORM_CODES = (
    "(select coalesce(array_agg(p.code order by p.hub_warehouse_id), '{swiftcart}')"
    " from platforms p where p.run_id = r.id) as platforms"
)


def run(conn, run_id: int) -> dict | None:
    return _one(
        conn,
        "select r.id, r.scenario, r.seed, r.starts_at, r.hours, r.sim_now, "
        + PLATFORM_CODES
        + " from sim_runs r where r.id = %s",
        (run_id,),
    )


def runs(conn, limit: int = 30) -> list[dict]:
    return _all(
        conn,
        """
        select r.id, r.scenario, r.starts_at, r.hours, r.sim_now, r.created_at,
               (select count(*) from cases c where c.run_id = r.id) as cases,
        """
        + PLATFORM_CODES
        + """
        from sim_runs r order by r.id desc limit %s
        """,
        (limit,),
    )


def store_status(conn, run_id: int, now: datetime) -> list[dict]:
    """Every store with the SKUs that are out, failing orders, or at risk right now."""
    stores = _all(
        conn,
        """
        select s.id, s.code, s.name, s.area, s.lat, s.lng, s.platform,
               coalesce(array_agg(k.code order by k.code) filter (where not h.available), '{}')
                 as out_skus,
               coalesce(array_agg(k.code order by k.code)
                 filter (where h.available and h.units_cancelled > 0), '{}') as failing_skus
        from stores s
        left join store_hourly h on h.store_id = s.id and h.ts = %(last)s
        left join skus k on k.id = h.sku_id
        where s.run_id = %(run)s
        group by s.id order by s.id
        """,
        {"run": run_id, "last": now - timedelta(hours=1)},
    )
    risk = {
        r["store_id"]: r["skus"]
        for r in _all(
            conn,
            """
            select a.store_id, array_agg(distinct k.code) as skus
            from alerts a
            join cases c on c.id = a.case_id
            join skus k on k.id = a.sku_id
            where a.run_id = %s and a.kind = 'predicted' and c.status = any(%s) and a.ts > %s
            group by a.store_id
            """,
            (run_id, ACTIVE, now - RISK_WINDOW),
        )
    }
    stock = {
        r["store_id"]: r
        for r in _all(
            conn,
            """
            select h.store_id, sum(h.stock_units)::int as stock_units,
                   sum(t.target_level)::int as target
            from store_hourly h
            left join lateral (
              select target_level from reorder_levels r
              where r.store_id = h.store_id and r.sku_id = h.sku_id and r.ts <= h.ts
              order by r.ts desc limit 1
            ) t on true
            where h.run_id = %s and h.ts = %s
            group by h.store_id
            """,
            (run_id, now - timedelta(hours=1)),
        )
    }
    for s in stores:
        s["stock_units"] = stock.get(s["id"], {}).get("stock_units") or 0
        s["target_units"] = stock.get(s["id"], {}).get("target") or 0
        bad = set(s["out_skus"]) | set(s["failing_skus"])
        s["risk_skus"] = sorted(set(risk.get(s["id"], [])) - bad)
        if s["out_skus"]:
            s["status"] = "out"
        elif s["failing_skus"]:
            s["status"] = "failing"
        elif s["risk_skus"]:
            s["status"] = "at_risk"
        else:
            s["status"] = "fine"
    return stores


LOST_ESTIMATE = """
    select c.id as case_id,
           coalesce(sum(greatest(coalesce(f.units, 0), h.units_cancelled)), 0)::float as units,
           coalesce(sum(greatest(coalesce(f.units, 0), h.units_cancelled) * k.mrp * 0.95), 0)::float
             as revenue
    from cases c
    join skus k on k.id = c.sku_id
    join (select distinct case_id, store_id from alerts) cs on cs.case_id = c.id
    join store_hourly h
      on h.store_id = cs.store_id and h.sku_id = c.sku_id
     and h.ts >= c.opened_at - interval '2 hours'
     and h.ts < coalesce(c.recovered_at, %(now)s)
     and (not h.available or h.units_cancelled > 0)
    left join lateral (
      select units from forecasts f
      where f.store_id = h.store_id and f.sku_id = h.sku_id and f.ts = h.ts
      order by made_at desc limit 1
    ) f on true
    where c.id = any(%(ids)s)
    group by c.id
"""


def cases(conn, run_id: int, now: datetime) -> list[dict]:
    rows = _all(
        conn,
        """
        select c.id, c.status, c.opened_at, c.updated_at, c.recovered_at, c.platform,
               coalesce(p.name, 'SwiftCart') as platform_name,
               k.code as sku_code, k.name as sku_name, k.category,
               count(distinct a.store_id) as stores_affected,
               count(distinct a.store_id) filter (where h.available is false
                 or h.units_cancelled > 0) as stores_out_now,
               min(a.predicted_out_at) filter (where a.kind = 'predicted'
                 and a.predicted_out_at >= %(now)s) as next_predicted_out
        from cases c
        join skus k on k.id = c.sku_id
        left join platforms p on p.run_id = c.run_id and p.code = c.platform
        left join alerts a on a.case_id = c.id
        left join store_hourly h
          on h.store_id = a.store_id and h.sku_id = c.sku_id and h.ts = %(last)s
        where c.run_id = %(run)s
        group by c.id, p.name, k.code, k.name, k.category
        order by (c.status = any(%(active)s)) desc, c.opened_at desc
        """,
        {"run": run_id, "now": now, "last": now - timedelta(hours=1), "active": ACTIVE},
    )
    lost = {
        r["case_id"]: r
        for r in _all(conn, LOST_ESTIMATE, {"now": now, "ids": [r["id"] for r in rows]})
    }
    ids = [r["id"] for r in rows]
    found = {
        f["case_id"]: f
        for f in _all(
            conn,
            """
            select distinct on (case_id) case_id, primary_cause, variant, confidence, responsible,
                   causes, responsible_platform
            from findings where case_id = any(%s) order by case_id, sim_ts desc, id desc
            """,
            (ids,),
        )
    }
    waiting = dict(
        conn.execute(
            "select case_id, count(*) from actions where case_id = any(%s) and status = 'proposed'"
            " and tier = 'needs_approval' group by case_id",
            (ids,),
        ).fetchall()
    )
    for r in rows:
        est = lost.get(r["id"], {})
        r["lost_units_est"] = round(est.get("units", 0.0))
        r["lost_revenue_est"] = round(est.get("revenue", 0.0))
        f = found.get(r["id"])
        r["cause"] = _cause_brief(f) if f else None
        r["awaiting_approval"] = waiting.get(r["id"], 0)
    return rows


def _cause_brief(f: dict) -> dict:
    return {
        "cause": f["primary_cause"],
        "variant": f["variant"],
        "label": describe(f["primary_cause"], f["variant"]),
        "confidence": f["confidence"],
        "responsible": f["responsible"],
        "responsible_platform": f.get("responsible_platform"),
        "also": [c["label"] for c in f["causes"][1:]],
    }


def case_detail(conn, case_id: int) -> dict | None:
    case = _one(
        conn,
        """
        select c.*, k.code as sku_code, k.name as sku_name, k.category, k.mrp,
               r.sim_now, r.scenario, coalesce(p.name, 'SwiftCart') as platform_name,
               w.code as hub_code, w.name as hub_name
        from cases c join skus k on k.id = c.sku_id join sim_runs r on r.id = c.run_id
        left join platforms p on p.run_id = c.run_id and p.code = c.platform
        left join warehouses w on w.run_id = c.run_id and w.owner = 'platform'
                              and coalesce(w.platform, 'swiftcart') = c.platform
        where c.id = %s
        """,
        (case_id,),
    )
    if case is None:
        return None
    now, run_id, sku_id = case["sim_now"], case["run_id"], case["sku_id"]
    platform = case.get("platform") or "swiftcart"
    last = now - timedelta(hours=1)

    case["alerts"] = _all(
        conn,
        """
        select a.id, a.ts, a.kind, a.stock_units, a.predicted_out_at, a.source_table,
               a.source_row_id, s.code as store_code, s.area
        from alerts a join stores s on s.id = a.store_id
        where a.case_id = %s order by a.ts, s.area
        """,
        (case_id,),
    )
    case["stores"] = _all(
        conn,
        """
        select s.id, s.code, s.area, h.stock_units, h.available, h.units_cancelled,
               min(a.ts) as first_alert_at,
               (array_agg(a.kind order by a.ts))[1] as first_alert_kind
        from alerts a
        join stores s on s.id = a.store_id
        left join store_hourly h on h.store_id = s.id and h.sku_id = a.sku_id and h.ts = %s
        where a.case_id = %s
        group by s.id, s.code, s.area, h.stock_units, h.available, h.units_cancelled
        order by h.available nulls last, s.area
        """,
        (last, case_id),
    )
    for s in case["stores"]:
        if s["available"] is False:
            s["status"] = "out"
        elif s["units_cancelled"]:
            s["status"] = "failing"
        else:
            s["status"] = "fine"

    start = case["opened_at"] - timedelta(hours=24)
    end = min(now, (case["recovered_at"] or now) + timedelta(hours=12))
    case["timeline"] = _all(
        conn,
        """
        select h.ts,
               count(*) filter (where not h.available) as stores_out,
               sum(h.stock_units) as store_stock,
               sum(h.units_sold) as units_sold,
               sum(h.units_cancelled) as units_cancelled,
               (select w.stock_units
                  from warehouse_hourly w join warehouses x on x.id = w.warehouse_id
                 where x.run_id = %(run)s and x.owner = 'platform' and w.sku_id = %(sku)s
                   and coalesce(x.platform, 'swiftcart') = %(platform)s
                   and w.ts = h.ts) as hub_stock
        from store_hourly h
        join stores s on s.id = h.store_id and s.platform = %(platform)s
        where h.run_id = %(run)s and h.sku_id = %(sku)s and h.ts >= %(start)s and h.ts < %(end)s
        group by h.ts order by h.ts
        """,
        {"run": run_id, "sku": sku_id, "start": start, "end": end, "platform": platform},
    )
    case["audit"] = _all(
        conn,
        "select id, sim_ts, actor, action, details from audit_log where case_id = %s order by id",
        (case_id,),
    )
    est = _one(conn, LOST_ESTIMATE, {"now": now, "ids": [case_id]}) or {}
    case["lost_units_est"] = round(est.get("units", 0.0))
    case["lost_revenue_est"] = round(est.get("revenue", 0.0))
    waste = _one(
        conn,
        """
        select coalesce(sum(a.spend), 0)::float as spend
        from ad_hourly a
        join ad_campaigns c on c.id = a.campaign_id
        join store_hourly h on h.store_id = c.store_id and h.sku_id = c.sku_id and h.ts = a.ts
        where c.sku_id = %s and c.store_id in (select store_id from alerts where case_id = %s)
          and a.ts >= %s and not h.available
        """,
        (sku_id, case_id, case["opened_at"] - timedelta(hours=2)),
    )
    case["ad_spend_while_out"] = round(waste["spend"]) if waste else 0
    findings = _all(
        conn,
        """
        select id, sim_ts, method, model, primary_cause, variant, responsible, confidence, causes,
               summary, signals, usage, responsible_platform
        from findings where case_id = %s order by sim_ts, id
        """,
        (case_id,),
    )
    case["findings"] = [
        {k: f[k] for k in ("id", "sim_ts", "method", "model", "summary", "confidence")}
        | {"label": describe(f["primary_cause"], f["variant"])}
        for f in findings
    ]
    if findings:
        f = findings[-1]
        evidence = _all(
            conn,
            "select cause, source_table, source_row_id, claim from evidence where finding_id = %s"
            " order by id",
            (f["id"],),
        )
        case["cause"] = _cause_brief(f) | {
            "finding_id": f["id"],
            "at": f["sim_ts"],
            "method": f["method"],
            "model": f["model"],
            "summary": f["summary"],
            "causes": [
                c | {"evidence": [e for e in evidence if e["cause"] == c["cause"]]}
                for c in f["causes"]
            ],
            "signals": f["signals"],
        }
    else:
        case["cause"] = None
    case["actions"] = _all(
        conn,
        """
        select id, sim_ts, agent, kind, tier, status, title, params, approved_by, approved_at,
               executed_at, result
        from actions where case_id = %s and status <> 'superseded' order by id
        """,
        (case_id,),
    )
    for a in case["actions"]:
        p = a["params"] or {}
        a["params"] = {k: v for k, v in p.items() if k not in ("evidence", "sku_id", "price")}
        a["evidence_count"] = len(p.get("evidence", []))
    case["messages"] = _all(
        conn,
        """
        select id, action_id, sim_ts, direction, counterpart, subject, body, model, outcome,
               source, sender, platform
        from messages where case_id = %s order by sim_ts, id
        """,
        (case_id,),
    )
    return case


def ads(conn, run_id: int, now: datetime) -> dict:
    totals = _one(
        conn,
        """
        select coalesce(sum(a.spend), 0)::float as spend,
               coalesce(sum(a.spend) filter (where not h.available), 0)::float as spend_while_out,
               coalesce(sum(a.attributed_units), 0) as attributed_units
        from ad_hourly a
        join ad_campaigns c on c.id = a.campaign_id
        join store_hourly h on h.store_id = c.store_id and h.sku_id = c.sku_id and h.ts = a.ts
        where a.run_id = %s
        """,
        (run_id,),
    )
    by_sku = _all(
        conn,
        """
        select k.code, k.name,
               sum(a.spend)::float as spend,
               coalesce(sum(a.spend) filter (where not h.available), 0)::float as spend_while_out,
               count(*) filter (where not h.available) as store_hours_out
        from ad_hourly a
        join ad_campaigns c on c.id = a.campaign_id
        join skus k on k.id = c.sku_id
        join store_hourly h on h.store_id = c.store_id and h.sku_id = c.sku_id and h.ts = a.ts
        where a.run_id = %s
        group by k.code, k.name
        order by spend_while_out desc, spend desc
        """,
        (run_id,),
    )
    hourly = _all(
        conn,
        """
        select a.ts,
               coalesce(sum(a.spend) filter (where not h.available), 0)::float as spend_while_out,
               sum(a.spend)::float as spend
        from ad_hourly a
        join ad_campaigns c on c.id = a.campaign_id
        join store_hourly h on h.store_id = c.store_id and h.sku_id = c.sku_id and h.ts = a.ts
        where a.run_id = %s and a.ts >= %s
        group by a.ts order by a.ts
        """,
        (run_id, now - timedelta(hours=48)),
    )
    paused = _all(
        conn,
        """
        select distinct on (e.campaign_id) e.campaign_id, e.ts, e.status, e.actor,
               s.code as store_code, s.area, k.code as sku_code, k.name as sku_name
        from ad_status_events e
        join ad_campaigns c on c.id = e.campaign_id
        join stores s on s.id = c.store_id join skus k on k.id = c.sku_id
        where e.run_id = %s
        order by e.campaign_id, e.ts desc, e.id desc
        """,
        (run_id,),
    )
    return {
        "totals": totals,
        "by_sku": by_sku,
        "hourly": hourly,
        "paused": [p for p in paused if p["status"] == "paused"],
        "saved_est": ad_spend_avoided(conn, run_id, now),
    }


def ad_spend_avoided(conn, run_id: int, now: datetime) -> float:
    """Spend the Ads controller avoided: each paused campaign-hour at its daily budget / 24.

    An estimate (real spend follows the hour of day), labelled as one in the UI.
    """
    rows = conn.execute(
        """
        select e.campaign_id, e.ts, e.status, c.daily_budget::float
        from ad_status_events e join ad_campaigns c on c.id = e.campaign_id
        where e.run_id = %s and e.actor = 'ads' and e.ts <= %s
        order by e.campaign_id, e.ts, e.id
        """,
        (run_id, now),
    ).fetchall()
    saved, open_at = 0.0, {}
    for campaign, ts, status, budget in rows:
        if status == "paused":
            open_at[campaign] = (ts, budget)
        elif campaign in open_at:
            t0, b = open_at.pop(campaign)
            saved += (ts - t0).total_seconds() / 3600 * b / 24
    for t0, b in open_at.values():
        saved += (now - t0).total_seconds() / 3600 * b / 24
    return round(saved)


def insights(conn, run_id: int) -> dict:
    by_sku = _all(
        conn,
        """
        select k.code, k.name, count(*) as cases,
               count(*) filter (where c.status = 'recovered') as recovered
        from cases c join skus k on k.id = c.sku_id
        where c.run_id = %s group by k.code, k.name order by cases desc, k.code
        """,
        (run_id,),
    )
    stores = _all(
        conn,
        """
        select s.code, s.area,
               count(*) filter (where not h.available) as hours_out,
               count(distinct h.sku_id) filter (where not h.available) as skus_hit
        from store_hourly h join stores s on s.id = h.store_id
        where h.run_id = %s
        group by s.code, s.area
        having count(*) filter (where not h.available) > 0
        order by hours_out desc
        """,
        (run_id,),
    )
    heat = _all(
        conn,
        """
        select s.area, extract(hour from h.ts at time zone 'Asia/Kolkata')::int as hour,
               count(*) filter (where not h.available) as hours_out
        from store_hourly h join stores s on s.id = h.store_id
        where h.run_id = %s
        group by s.area, hour
        """,
        (run_id,),
    )
    daily = _all(
        conn,
        """
        select (h.ts at time zone 'Asia/Kolkata')::date as day,
               count(*) filter (where not h.available) as hours_out,
               count(distinct h.store_id) filter (where not h.available) as stores_hit
        from store_hourly h where h.run_id = %s
        group by day order by day
        """,
        (run_id,),
    )
    flow = _one(
        conn,
        """
        select (select count(*) from alerts where run_id = %(run)s) as alerts,
               (select count(*) from cases where run_id = %(run)s) as cases,
               (select count(distinct case_id) from findings
                 where run_id = %(run)s and primary_cause <> 'unknown') as cause_found,
               (select count(distinct case_id) from actions
                 where run_id = %(run)s and approved_by is not null) as approved,
               (select count(*) from cases
                 where run_id = %(run)s and status in ('recovered', 'closed')) as recovered
        """,
        {"run": run_id},
    )
    causes = _all(
        conn,
        """
        select f.primary_cause as cause, f.variant, count(*) as cases,
               avg(f.confidence)::float as confidence,
               count(*) filter (where c.status in ('recovered', 'closed')) as recovered
        from (select distinct on (case_id) case_id, primary_cause, variant, confidence
              from findings where run_id = %s order by case_id, sim_ts desc, id desc) f
        join cases c on c.id = f.case_id
        group by f.primary_cause, f.variant order by cases desc
        """,
        (run_id,),
    )
    for c in causes:
        c["label"] = describe(c["cause"], c["variant"])
    return {
        "cases_by_sku": by_sku,
        "fragile_stores": stores,
        "causes": causes,
        "heat": heat,
        "daily": daily,
        "flow": flow,
        "contacts": learn.contacts(conn, run_id),
        "contacts_by_platform": learn.contacts_by_platform(conn, run_id),
        "by_platform": platforms(conn, run_id)["platforms"],
    }


def reports(conn, run_id: int, now: datetime) -> list[dict]:
    """Weekly insights reports (agent/learn.py); the running week is built on the fly."""
    return learn.reports(conn, run_id, now)


def network(conn, run_id: int, now: datetime) -> dict:
    """Warehouses with their location, and the platform trucks on the road right now."""
    warehouses = _all(
        conn,
        "select code, name, city, owner, lat, lng, platform from warehouses where run_id = %s"
        " order by id",
        (run_id,),
    )
    mid_hour = now - timedelta(minutes=30)  # the hour just simulated
    trucks = _all(
        conn,
        """
        select t.store_id, sum(t.sent_qty)::int as units, count(distinct t.sku_id) as skus,
               min(t.dispatched_at) as dispatched_at, max(t.arrives_at) as arrives_at,
               min(w.code) as hub_code
        from platform_transfers t join warehouses w on w.id = t.warehouse_id
        where t.run_id = %s and t.dispatched_at <= %s and t.arrives_at > %s and t.sent_qty > 0
        group by t.store_id
        """,
        (run_id, mid_hour, mid_hour),
    )
    return {"warehouses": warehouses, "trucks": trucks}


def ad_spend_while_out(conn, run_id: int) -> float:
    # Starts from the few out-of-stock hours and looks each ad hour up by its unique key. Starting
    # from every ad hour made the plan depend on row estimates, which are always stale for the
    # newest run: it took about a second per call (it is on every overview refresh).
    row = _one(
        conn,
        """
        select coalesce(sum(a.spend), 0)::float as spend
        from store_hourly h
        join ad_campaigns c on c.store_id = h.store_id and c.sku_id = h.sku_id
        join ad_hourly a on a.campaign_id = c.id and a.ts = h.ts
        where h.run_id = %s and not h.available
        """,
        (run_id,),
    )
    return round(row["spend"]) if row else 0


def pulse(conn, run_id: int, now: datetime, back_hours: int = 36, ahead_hours: int = 6) -> list:
    """City units sold per hour next to the forecast that was in force for that hour."""
    start, end = now - timedelta(hours=back_hours), now + timedelta(hours=ahead_hours)
    sold = {
        r["ts"]: r
        for r in _all(
            conn,
            """
            select ts, sum(units_sold)::int as sold, sum(units_cancelled)::int as cancelled,
                   count(distinct store_id) filter (where not available) as stores_out
            from store_hourly where run_id = %s and ts >= %s and ts < %s
            group by ts
            """,
            (run_id, start, now),
        )
    }
    by_refit: dict[datetime, dict[datetime, float]] = {}
    for r in _all(
        conn,
        """
        select made_at, ts, sum(units)::float as units from forecasts
        where run_id = %s and made_at <= %s and ts >= %s and ts < %s
        group by made_at, ts
        """,
        (run_id, now, start, end),
    ):
        by_refit.setdefault(r["made_at"], {})[r["ts"]] = r["units"]
    refits = sorted(by_refit)
    out = []
    ts = start
    while ts < end:
        known = [m for m in refits if m <= ts] or refits[:1]
        forecast = None
        for m in reversed(known):  # the latest forecast made before this hour that covers it
            if ts in by_refit[m]:
                forecast = round(by_refit[m][ts], 1)
                break
        row = sold.get(ts)
        out.append(
            {
                "ts": ts,
                "sold": row["sold"] if row else None,
                "cancelled": row["cancelled"] if row else None,
                "stores_out": row["stores_out"] if row else None,
                "forecast": forecast,
            }
        )
        ts += timedelta(hours=1)
    return out


def activity(conn, run_id: int, limit: int = 16) -> list[dict]:
    """The most recent agent actions, newest first, with the store and product they concern."""
    return _all(
        conn,
        """
        select a.id, a.sim_ts, a.actor, a.action, a.case_id, a.details,
               s.area, k.code as sku_code, k.name as sku_name
        from audit_log a
        left join cases c on c.id = a.case_id
        left join skus k on k.id = c.sku_id
        left join stores s on s.id = (a.details ->> 'store_id')::bigint
        where a.run_id = %s
        order by a.id desc limit %s
        """,
        (run_id, limit),
    )


AGENT_ACTORS = ["monitor", "investigator", "resolver", "communicator", "ads"]


def agent_counts(conn, run_id: int) -> list[dict]:
    """How often each agent did each thing in the run (tool calls by tool, ads by on or off)."""
    return _all(
        conn,
        """
        select actor, action, details ->> 'tool' as tool,
               (details ->> 'active')::boolean as active, count(*)::int as n
        from audit_log
        where run_id = %s
        group by 1, 2, 3, 4
        order by 1, 2
        """,
        (run_id,),
    )


def agent_lines(conn, run_id: int) -> list[dict]:
    """The latest thing each agent did (tool calls folded into the agent that made them)."""
    return _all(
        conn,
        """
        select distinct on (a.actor) a.id, a.sim_ts, a.actor, a.action, a.case_id, a.details,
               s.area, k.code as sku_code, k.name as sku_name
        from audit_log a
        left join cases c on c.id = a.case_id
        left join skus k on k.id = c.sku_id
        left join stores s on s.id = (a.details ->> 'store_id')::bigint
        where a.run_id = %s and a.actor = any(%s) and a.action <> 'forecast_refit'
        order by a.actor, a.id desc
        """,
        (run_id, AGENT_ACTORS),
    )


def platforms(conn, run_id: int) -> dict:
    """Each platform of the run side by side: its hub and people, stores, cases, hours out,
    and how often a finding held it responsible."""
    rows = _all(
        conn,
        """
        select coalesce(w.platform, 'swiftcart') as code, coalesce(p.name, 'SwiftCart') as name,
               w.code as hub_code, w.name as hub_name, w.lat as hub_lat, w.lng as hub_lng,
               p.am_name, p.support_name, coalesce(p.rules, '{}') as rules
        from warehouses w
        left join platforms p on p.hub_warehouse_id = w.id
        where w.run_id = %s and w.owner = 'platform'
        order by w.id
        """,
        (run_id,),
    )
    stores = dict(
        conn.execute(
            "select platform, count(*) from stores where run_id = %s group by platform", (run_id,)
        ).fetchall()
    )
    cases = {
        r["platform"]: r
        for r in _all(
            conn,
            """
            select c.platform, count(*) as cases,
                   count(*) filter (where c.status = any(%s)) as active_cases,
                   count(*) filter (where c.status in ('recovered', 'closed')) as recovered,
                   count(*) filter (where f.responsible_platform = c.platform)
                     as platform_responsible_cases
            from cases c
            left join lateral (
              select responsible_platform from findings
              where case_id = c.id order by sim_ts desc, id desc limit 1
            ) f on true
            where c.run_id = %s
            group by c.platform
            """,
            (ACTIVE, run_id),
        )
    }
    out = {
        r["platform"]: r
        for r in _all(
            conn,
            """
            select s.platform, count(*) filter (where not h.available) as hours_out,
                   count(distinct h.store_id) filter (where not h.available) as stores_hit
            from store_hourly h join stores s on s.id = h.store_id
            where h.run_id = %s
            group by s.platform
            """,
            (run_id,),
        )
    }
    for r in rows:
        c, o = cases.get(r["code"], {}), out.get(r["code"], {})
        r["stores"] = stores.get(r["code"], 0)
        for k in ("cases", "active_cases", "recovered", "platform_responsible_cases"):
            r[k] = c.get(k, 0)
        r["hours_out"] = o.get("hours_out", 0)
        r["stores_hit"] = o.get("stores_hit", 0)
    return {"platforms": rows, "contacts": learn.contacts_by_platform(conn, run_id)}
