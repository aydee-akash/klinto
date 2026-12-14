"""Minuto, the second simulated platform: its world, its rules, its people, and the agents on it.

SwiftCart-only runs must not change at all; the numbers pinned at the bottom were taken from the
code before Minuto existed.
"""

from datetime import timedelta
from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from agent.learn import Learner, contacts_by_platform, markdown
from agent.monitor import Monitor
from agent.optimizer import Need, allocate, allocate_hubs
from agent.orchestrator import Orchestrator
from agent.tools import Tools
from api import queries as q
from evals.score import outcomes, score_run
from sim import config as C
from sim.counterparts import Counterparts
from sim.scenario import Injection, Scenario, load
from sim.world import World, _store_policy

SCENARIOS = Path(__file__).parent.parent / "sim" / "scenarios"
BOTH = ["swiftcart", "minuto"]
MN_STORES = ["MN-KOR", "MN-IND", "MN-HL", "MN-WHI", "MN-BEL", "MN-SR"]


def both(name: str, days: int, *injections: Injection, seed: int = 11) -> Scenario:
    return Scenario(name=name, seed=seed, days=days, platforms=BOTH, injections=list(injections))


def delist(platform: str, stores: list[str], sku: str = "TF-PANEER") -> Injection:
    return Injection(
        cause="listing_problem", variant="delisted", platform=platform, skus=[sku],
        stores=stores, day=2, hour=8, duration_hours=40,
    )  # fmt: skip


MN_CUT = Injection(
    cause="platform_not_moving", variant="low_reorder", platform="minuto",
    skus=["TF-CHIPS-MASALA"], stores=MN_STORES, day=2, hour=0, duration_hours=72,
    params={"factor": 0.25},
)  # fmt: skip


def run_agents(db, scenario: Scenario, hours: int | None = None):
    world = World(scenario, db)
    cp = Counterparts(db, world)
    orch = Orchestrator(
        db, world.run_id, Tools(db, world.run_id, world, cp), "rules", "template",
        auto_approve_after=1.0, approver="test-operator",
    )  # fmt: skip
    for _ in range(hours or scenario.hours):
        world.step(1)
        cp.tick()
        orch.tick()
    return world


def out_hours(db, run_id: int) -> dict[tuple[str, str], int]:
    rows = db.execute(
        """
        select s.platform, k.code, count(*) filter (where not h.available)
               + coalesce(sum(h.units_cancelled), 0)
        from store_hourly h join stores s on s.id = h.store_id join skus k on k.id = h.sku_id
        where h.run_id = %s group by 1, 2
        """,
        (run_id,),
    ).fetchall()
    return {(p, k): n for p, k, n in rows if n}


# ------------------------------------------------------------------ the world


def test_scenarios_opt_in_and_validate():
    assert Scenario(name="x").platforms == ["swiftcart"]  # SwiftCart alone by default
    assert Scenario(name="x", platforms=["minuto", "swiftcart"]).platforms == BOTH  # config order
    with pytest.raises(ValidationError):
        Scenario(name="x", platforms=["quickly"])
    with pytest.raises(ValidationError):  # an injection on a platform the scenario does not run
        Scenario(name="x", injections=[delist("minuto", ["MN-KOR"])])
    with pytest.raises(ValidationError):  # a SwiftCart store named on a Minuto injection
        Injection(cause="listing_problem", platform="minuto", skus=["TF-PANEER"],
                  stores=["BLR-KOR"], day=1, hour=0, duration_hours=4)  # fmt: skip
    codes = [s.code for p in C.PLATFORMS.values() for s in p.stores]
    assert len(codes) == len(set(codes)) == 30  # store codes unique across platforms
    assert load(SCENARIOS / "two_platforms.yaml").platforms == BOTH


def test_two_platform_world_conserves_stock_and_repeats(db):
    sc = both("t_mn_quiet", 3)
    a, b = World(sc, db), World(sc, db)
    a.run()
    b.run()
    assert not a.ledger_gap().any()
    assert len(a.stores) == 30 and set(a.store_platform) == set(BOTH)
    totals = """
        select s.platform, sum(h.units_sold), sum(h.revenue), sum(h.stock_units)
        from store_hourly h join stores s on s.id = h.store_id where h.run_id = %s
        group by 1 order by 1
    """
    assert db.execute(totals, (a.run_id,)).fetchall() == db.execute(totals, (b.run_id,)).fetchall()
    # Each platform's hub is its own warehouse row, and the run lists both platforms.
    hubs = db.execute(
        "select platform, code from warehouses where run_id = %s and owner = 'platform'"
        " order by id",
        (a.run_id,),
    ).fetchall()
    assert hubs == [("swiftcart", "SC-BLR-MH1"), ("minuto", "MN-BLR-MH1")]
    assert [p["code"] for p in q.platforms(db, a.run_id)["platforms"]] == BOTH


def test_adding_minuto_leaves_swiftcarts_customers_alone(db):
    """SwiftCart's demand comes from its own random stream: the same with or without Minuto."""
    sc = Scenario(name="t_sc", seed=11, days=2)
    alone, together = World(sc, db), World(sc.model_copy(update={"platforms": BOTH}), db)
    alone.run()
    together.run()
    demand = """
        select st.code, k.code, d.ts, d.demand from truth.demand_hourly d
        join stores st on st.id = d.store_id join skus k on k.id = d.sku_id
        where d.run_id = %s and st.platform = 'swiftcart' order by 1, 2, 3
    """
    assert (
        db.execute(demand, (alone.run_id,)).fetchall()
        == db.execute(demand, (together.run_id,)).fetchall()
    )


def test_each_platform_runs_by_its_own_rules(db):
    world = World(both("t_mn_rules", 3), db)
    world.run()
    rid = world.run_id
    trucks = db.execute(
        """
        select w.platform, extract(hour from t.dispatched_at at time zone 'Asia/Kolkata')::int,
               extract(epoch from t.arrives_at - t.dispatched_at)::int / 3600
        from platform_transfers t join warehouses w on w.id = t.warehouse_id
        where t.run_id = %s group by 1, 2, 3
        """,
        (rid,),
    ).fetchall()
    for plat in BOTH:
        spec = C.PLATFORMS[plat]
        mine = [(h, lead) for p, h, lead in trucks if p == plat]
        assert mine and {h for h, _ in mine} <= set(spec.store_cycle_hours)
        assert {lead for _, lead in mine} == {spec.store_lead_hours}
    pos = db.execute(
        """
        select o.platform, o.po_number,
               extract(hour from o.raised_at at time zone 'Asia/Kolkata')::int,
               extract(epoch from o.expires_at - o.raised_at)::int / 3600,
               w.code
        from purchase_orders o join warehouses w on w.id = o.warehouse_id where o.run_id = %s
        """,
        (rid,),
    ).fetchall()
    mn = [r for r in pos if r[0] == "minuto"]
    sc = [r for r in pos if r[0] == "swiftcart"]
    assert mn and sc
    assert all(r[1].startswith("MN-PO-") and r[2] == 7 and r[3] == 36 for r in mn)
    assert all(r[4] == "MN-BLR-MH1" for r in mn)
    assert all(r[1].startswith("PO-") and r[2] == C.PO_HOUR and r[3] == 48 for r in sc)
    slots = db.execute(
        """
        select extract(hour from d.slot_start at time zone 'Asia/Kolkata')::int,
               extract(epoch from d.slot_end - d.slot_start)::int / 3600
        from delivery_slots d join purchase_orders o on o.id = d.po_id
        where d.run_id = %s and o.platform = 'minuto'
        """,
        (rid,),
    ).fetchall()
    assert slots and {h for h, _ in slots} <= set(C.MINUTO.slot_start_hours)
    assert {n for _, n in slots} == {1}
    # Leaner reorder policy: for the same demand, lower reorder levels and targets.
    lam = np.array([[0.5, 1.0, 2.0]])
    sc_rop, sc_target = _store_policy(lam, C.SWIFTCART)
    mn_rop, mn_target = _store_policy(lam, C.MINUTO)
    assert (mn_rop <= sc_rop).all() and (mn_target < sc_target).all()


def test_a_minuto_cause_empties_minuto_shelves_only(db):
    world = World(both("t_mn_delist", 4, delist("minuto", ["MN-KOR", "MN-HL"])), db)
    world.run()
    assert not world.ledger_gap().any()
    hit = out_hours(db, world.run_id)
    assert hit.get(("minuto", "TF-PANEER"), 0) > 0
    assert ("swiftcart", "TF-PANEER") not in hit
    truth = db.execute(
        "select platform, cardinality(store_ids) from truth.injections where run_id = %s",
        (world.run_id,),
    ).fetchone()
    assert truth == ("minuto", 2)


def test_brand_side_causes_hit_one_platforms_pos_and_hub(db):
    unfilled = Injection(
        cause="po_problem", variant="unfilled", platform="minuto", skus=["TF-CHIPS-MASALA"],
        day=1, hour=0, duration_hours=96,
    )  # fmt: skip
    world = World(both("t_mn_unfilled", 5, unfilled, seed=5), db)
    world.run()
    expired = dict(
        db.execute(
            "select o.platform, count(*) from po_events e join purchase_orders o"
            " on o.id = e.po_id join skus k on k.id = o.sku_id where e.run_id = %s"
            " and e.event = 'expired' and k.code = 'TF-CHIPS-MASALA' group by 1",
            (world.run_id,),
        ).fetchall()
    )
    assert expired.get("minuto", 0) > 0 and "swiftcart" not in expired
    hit = out_hours(db, world.run_id)
    assert hit.get(("minuto", "TF-CHIPS-MASALA"), 0) > 0
    assert ("swiftcart", "TF-CHIPS-MASALA") not in hit


# ------------------------------------------------------------------ agents


def test_cases_are_per_sku_per_platform(db):
    sc = both(
        "t_mn_cases", 3, delist("swiftcart", ["BLR-KOR", "BLR-IND"]), delist("minuto", ["MN-KOR"])
    )
    world = World(sc, db)
    monitor = Monitor(db, world.run_id)
    for _ in range(2 * 24 + 4):
        world.step(1)
        monitor.tick()
    rows = db.execute(
        "select c.platform, count(distinct a.store_id), bool_and(s.platform = c.platform)"
        " from cases c join skus k on k.id = c.sku_id join alerts a on a.case_id = c.id"
        " join stores s on s.id = a.store_id"
        " where c.run_id = %s and k.code = 'TF-PANEER' group by c.platform order by 1",
        (world.run_id,),
    ).fetchall()
    assert rows == [("minuto", 1, True), ("swiftcart", 2, True)]


def test_counterparts_per_platform(db):
    world = World(both("t_mn_people", 4, MN_CUT), db)
    world.step(30)  # Minuto's reorder levels were cut at day 2, 00:00
    cp = Counterparts(db, world)
    case = db.execute(
        "insert into cases (run_id, sku_id, city, opened_at, updated_at, platform)"
        " select %s, id, 'Bengaluru', %s, %s, 'minuto' from skus where run_id = %s and code = %s"
        " returning id",
        (world.run_id, world.ts(30), world.ts(30), world.run_id, "TF-CHIPS-MASALA"),
    ).fetchone()[0]
    rows = {"table": "reorder_levels", "row_id": 1, "claim": "cut"}
    sales = {"table": "store_hourly", "row_id": 2, "claim": "sold 9"}
    ask = {
        "subject": "Reorder levels",
        "body": "...",
        "request": "raise_reorder_levels",
        "sku": "TF-CHIPS-MASALA",
        "stores": ["MN-KOR", "MN-IND"],
        "platform": "minuto",
    }
    cp.receive_email(world.ts(30), case, None, "platform_am", {**ask, "evidence": [rows]})
    cp.receive_email(world.ts(30), case, None, "platform_am", {**ask, "evidence": [rows, sales]})
    # The same stores sent to SwiftCart's account manager: not hers.
    cp.receive_email(world.ts(30), case, None, "platform_am",
                     {**ask, "platform": "swiftcart", "evidence": [rows, sales]})  # fmt: skip
    world.step(3)
    cp.tick()
    early = db.execute(
        "select platform, outcome from messages where case_id = %s and direction = 'in'"
        " order by id",
        (case,),
    ).fetchall()
    assert early == [("swiftcart", "needs_more")]  # SwiftCart answers in 2 hours, Minuto in 4
    world.step(10)
    cp.tick()
    replies = db.execute(
        "select platform, outcome, body from messages where case_id = %s and direction = 'in'"
        " order by sim_ts, id",
        (case,),
    ).fetchall()
    assert [r[:2] for r in replies] == [
        ("swiftcart", "needs_more"),
        ("minuto", "needs_more"),  # reorder rows alone are not enough for Minuto
        ("minuto", "agreed"),
    ]
    assert "Minuto" in replies[2][2]
    k, kor = world.sku_index["TF-CHIPS-MASALA"], world.store_index["MN-KOR"]
    assert world.rop[kor, k] == world.base_rop[kor, k]  # restored at Minuto's next cycle


def test_minuto_case_emails_minutos_am_and_follows_up(db):
    world = run_agents(db, both("t_mn_agents", 4, MN_CUT), hours=3 * 24 + 12)
    rid = world.run_id
    case_id, platform = db.execute(
        "select c.id, c.platform from cases c join skus k on k.id = c.sku_id"
        " where c.run_id = %s and k.code = 'TF-CHIPS-MASALA' order by c.id limit 1",
        (rid,),
    ).fetchone()
    assert platform == "minuto"
    f = db.execute(
        "select primary_cause, responsible, responsible_platform, summary from findings"
        " where case_id = %s order by id limit 1",
        (case_id,),
    ).fetchone()
    assert f[:3] == ("platform_not_moving", "platform", "minuto")
    assert "Minuto" in f[3]
    msgs = db.execute(
        "select m.direction, m.platform, m.outcome, a.params -> 'evidence', a.params"
        " from messages m join actions a on a.id = m.action_id"
        " where m.case_id = %s order by m.sim_ts, m.id",
        (case_id,),
    ).fetchall()
    assert msgs and {m[1] for m in msgs} == {"minuto"}  # never SwiftCart's people
    outcomes_ = [m[2] for m in msgs if m[0] == "in"]
    assert outcomes_[0] == "needs_more" and "agreed" in outcomes_
    follow = [m for m in msgs if m[0] == "out" and "follow_up_of" in m[4]]
    assert follow and "store_hourly" in {e["table"] for e in follow[0][3]}
    assert not db.execute(
        "select 1 from messages where run_id = %s and platform = 'swiftcart'", (rid,)
    ).fetchone()
    # Ads were paused in Minuto stores only.
    paused = db.execute(
        "select distinct s.platform from ad_status_events e join ad_campaigns c"
        " on c.id = e.campaign_id join stores s on s.id = c.store_id"
        " where e.run_id = %s and e.status = 'paused'",
        (rid,),
    ).fetchall()
    assert paused == [("minuto",)]
    # Learner: per-platform contacts and the per-platform section of the weekly report.
    am = {
        c["platform"]: c for c in contacts_by_platform(db, rid) if c["counterpart"] == "platform_am"
    }
    assert am["minuto"]["requests"] >= 2 and am["minuto"]["needs_more"] >= 1
    assert am["swiftcart"]["requests"] == 0
    ids = Learner(db, rid).rebuild(world.ts(world.hour))
    body, md = db.execute(
        "select body, markdown from insights_reports where id = %s", (ids[0],)
    ).fetchone()
    assert [p["platform"] for p in body["platforms"]] == BOTH
    assert "## Platforms" in md and "Minuto account manager" in md
    assert md == markdown(body)
    # API: additive platform fields.
    cases = q.cases(db, rid, world.ts(world.hour))
    mine = next(c for c in cases if c["id"] == case_id)
    assert mine["platform"] == "minuto" and mine["platform_name"] == "Minuto"
    assert mine["cause"]["responsible_platform"] == "minuto"
    detail = q.case_detail(db, case_id)
    assert detail["hub_code"] == "MN-BLR-MH1" and detail["timeline"]
    assert {m["platform"] for m in detail["messages"]} == {"minuto"}


def test_optimizer_splits_short_stock_between_platforms():
    stock = {"brand": 500, "brand_alt": 300}
    sc = Need("TF-COLA", 600, 40.0, 300, stock, "swiftcart")
    mn = Need("TF-COLA", 300, 40.0, 150, stock, "minuto")
    plan = allocate_hubs([sc, mn])
    got = {hub: sum(lines.values()) for (_, hub), lines in plan.items()}
    spare = 500 - 0.5 * 450 + 300  # Bengaluru keeps half a day of both platforms' sales
    assert sum(got.values()) == pytest.approx(spare, abs=2)
    # Each hub gets the same share of its shortfall (about 64%), not one hub all of it.
    assert got["swiftcart"] / 600 == pytest.approx(got["minuto"] / 300, abs=0.01)
    assert sum(lines.get("brand", 0) for lines in plan.values()) <= 275
    # One hub alone: planned exactly as before.
    assert allocate([sc]) == {"TF-COLA": allocate_hubs([sc])[("TF-COLA", "swiftcart")]}


def test_acting_on_the_wrong_platform_is_a_wrong_action(db):
    world = World(both("t_mn_score", 3, delist("minuto", ["MN-KOR", "MN-HL"])), db)
    monitor = Monitor(db, world.run_id)
    for _ in range(2 * 24 + 2):
        world.step(1)
        monitor.tick()
    case = db.execute(
        "select id from cases where run_id = %s and platform = 'minuto'", (world.run_id,)
    ).fetchone()[0]
    for plat in ("minuto", "swiftcart"):  # the right desk, then the wrong one
        db.execute(
            "insert into actions (run_id, case_id, sim_ts, agent, kind, tier, status, title,"
            " params, executed_at) values (%s,%s,%s,'resolver','raise_ticket','auto','executed',"
            " 'Ticket', %s, %s)",
            (world.run_id, case, world.ts(50), f'{{"platform": "{plat}"}}', world.ts(50)),
        )
    scored = score_run(db, world.run_id)
    row = next(c for c in scored["cases"] if c["case_id"] == case)
    assert row["truth"] == ["listing_problem"] and row["truth_platforms"] == ["minuto"]
    assert scored["injections"] == [
        {"cause": "listing_problem", "variant": "delisted", "responsible": "platform",
         "platform": "minuto"}
    ]  # fmt: skip
    out = outcomes(db, world.run_id, scored)
    assert out["wrong_actions"] == 1 and out["wrong_platform_actions"] == 1
    assert "swiftcart" in out["wrong_action_list"][0]["why"]


# ------------------------------------------------------------- SwiftCart unchanged

# Totals from the code before Minuto existed (same scenarios, same days).
PINNED = {
    ("low_reorder", 4): (17650, 814781.75, 37, 8716836, 65154.46, 16380, 90, 16416, 18),
    ("rejection", 5): (22333, 1018651.75, 5, 10812324, 81540.07, 20509, 120, 20700, 2279),
}


@pytest.mark.parametrize(("name", "days"), list(PINNED))
def test_swiftcart_only_runs_are_unchanged(db, name, days):
    sc = load(SCENARIOS / f"{name}.yaml").model_copy(update={"days": days})
    world = World(sc, db)
    world.run()
    got = db.execute(
        """
        select (select sum(units_sold) from store_hourly where run_id = %(r)s),
               (select sum(revenue) from store_hourly where run_id = %(r)s)::float,
               (select count(*) filter (where not available) from store_hourly
                 where run_id = %(r)s),
               (select sum(stock_units) from warehouse_hourly where run_id = %(r)s),
               (select sum(spend) from ad_hourly where run_id = %(r)s)::float,
               (select sum(clicks) from ad_hourly where run_id = %(r)s),
               (select count(*) from po_events where run_id = %(r)s),
               (select sum(sent_qty) from platform_transfers where run_id = %(r)s),
               (select sum(rejected_qty) from qc_inspections where run_id = %(r)s)
        """,
        {"r": world.run_id},
    ).fetchone()
    assert got == PINNED[name, days]
    assert db.execute(
        "select count(*), min(platform) from stores where run_id = %s", (world.run_id,)
    ).fetchone() == (20, "swiftcart")
    assert world.ts(0) + timedelta(hours=days * 24) == world.ts(world.hour)
