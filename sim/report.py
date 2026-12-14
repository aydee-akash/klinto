"""Plain summaries of a finished run, read back from the database."""

import psycopg

STOCKOUTS_BY_SKU = """
select k.code,
       count(*) filter (where not h.available)            as stockout_store_hours,
       count(distinct h.store_id) filter (where not h.available) as stores_hit,
       coalesce(sum(h.units_cancelled), 0)                 as cancelled_units,
       coalesce(sum(d.lost), 0)                            as lost_units,
       coalesce(sum(a.spend) filter (where not h.available), 0) as ad_spend_while_out
from store_hourly h
join skus k on k.id = h.sku_id
join truth.demand_hourly d on d.store_id = h.store_id and d.sku_id = h.sku_id and d.ts = h.ts
join ad_campaigns c on c.store_id = h.store_id and c.sku_id = h.sku_id
join ad_hourly a on a.campaign_id = c.id and a.ts = h.ts
where h.run_id = %s
group by k.code
order by stockout_store_hours desc, k.code
"""


def stockouts_by_sku(conn: psycopg.Connection, run_id: int) -> list[tuple]:
    return conn.execute(STOCKOUTS_BY_SKU, (run_id,)).fetchall()


def print_summary(conn: psycopg.Connection, run_id: int) -> None:
    run = conn.execute(
        "select scenario, seed, starts_at, hours from sim_runs where id = %s", (run_id,)
    ).fetchone()
    name, seed, starts_at, hours = run
    print(f"Run {run_id}: scenario '{name}', seed {seed}, {hours} hours from {starts_at:%d %b %Y}")

    injections = conn.execute(
        "select cause, variant, responsible, cardinality(store_ids), starts_at, ends_at"
        " from truth.injections where run_id = %s order by starts_at",
        (run_id,),
    ).fetchall()
    print(f"\nInjected causes: {len(injections) or 'none'}")
    for cause, variant, resp, n_stores, start, end in injections:
        when = f"{start:%d %b %H:%M} to {end:%d %b %H:%M}"
        print(f"  {cause}/{variant} ({resp}), {n_stores} stores, {when}")

    rows = [r for r in stockouts_by_sku(conn, run_id) if r[1] or r[3]]
    print(f"\nSKUs with stockouts: {len(rows) or 'none'}")
    if rows:
        head = ("SKU", "store-hours", "stores", "cancelled", "lost units", "ad spend out")
        print(_row(head))
        for code, n_hours, stores, cancelled, lost, spend in rows:
            print(_row((code, n_hours, stores, cancelled, lost, f"Rs {spend:,.0f}")))


def _row(cells: tuple) -> str:
    first, *rest = cells
    widths = (12, 8, 10, 12, 14)
    return f"  {first:<16}" + "".join(f"{c:>{w}}" for c, w in zip(rest, widths, strict=True))
