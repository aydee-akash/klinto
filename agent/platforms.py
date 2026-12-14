"""The platforms in a run, as the agents see them: public rows only (platforms, warehouses, stores).

A run has one platform (SwiftCart) unless its scenario added Minuto. Each platform has its own
dark stores, mother hub, purchase orders, account manager and support desk; a case is about one
SKU on one platform. Runs written before platforms existed have no `platforms` rows: their one
platform hub is SwiftCart's.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import psycopg

DEFAULT = "swiftcart"


@dataclass
class PlatformInfo:
    code: str
    name: str
    hub_id: int
    hub_code: str
    hub_name: str
    city: str
    am_name: str | None = None
    support_name: str | None = None
    rules: dict = field(default_factory=dict)
    store_ids: list[int] = field(default_factory=list)


def run_platforms(conn: psycopg.Connection, run_id: int) -> dict[str, PlatformInfo]:
    """Platforms of a run in hub order (the run's first platform first)."""
    rows = conn.execute(
        """
        select coalesce(w.platform, %s), coalesce(p.name, 'SwiftCart'), w.id, w.code, w.name,
               w.city, p.am_name, p.support_name, coalesce(p.rules, '{}')
        from warehouses w
        left join platforms p on p.hub_warehouse_id = w.id
        where w.run_id = %s and w.owner = 'platform'
        order by w.id
        """,
        (DEFAULT, run_id),
    ).fetchall()
    out = {r[0]: PlatformInfo(*r) for r in rows}
    for store_id, code in conn.execute(
        "select id, platform from stores where run_id = %s order by id", (run_id,)
    ):
        if code in out:
            out[code].store_ids.append(store_id)
    return out


def case_platform(conn: psycopg.Connection, case_id: int) -> PlatformInfo:
    run_id, code = conn.execute(
        "select run_id, platform from cases where id = %s", (case_id,)
    ).fetchone()
    plats = run_platforms(conn, run_id)
    return plats.get(code) or next(iter(plats.values()))
