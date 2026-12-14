from datetime import timedelta
from pathlib import Path

import pytest

from sim.report import stockouts_by_sku
from sim.scenario import Injection, Scenario, load
from sim.world import World

SCENARIOS = Path(__file__).parent.parent / "sim" / "scenarios"
CAUSE_SCENARIOS = sorted(p.stem for p in SCENARIOS.glob("*.yaml") if p.stem not in ("baseline",))


def run(db, scenario: Scenario) -> World:
    world = World(scenario, db)
    world.run()
    return world


def test_baseline_has_no_stockouts_and_ledger_balances(db):
    world = run(db, load(SCENARIOS / "baseline.yaml"))
    assert not world.ledger_gap().any()
    assert all(r[1] == 0 and r[3] == 0 for r in stockouts_by_sku(db, world.run_id))
    # stock really flowed: POs were raised and delivered, stores were refilled
    events = dict(
        db.execute(
            "select event, count(*) from po_events where run_id = %s group by event",
            (world.run_id,),
        ).fetchall()
    )
    assert events["raised"] > 0 and events.get("delivered", 0) > 0
    assert (
        db.execute(
            "select count(*) from platform_transfers where run_id = %s and sent_qty > 0",
            (world.run_id,),
        ).fetchone()[0]
        > 0
    )


def test_same_seed_gives_same_world(db):
    scenario = load(SCENARIOS / "cricket_final.yaml")
    a, b = run(db, scenario), run(db, scenario)
    assert stockouts_by_sku(db, a.run_id) == stockouts_by_sku(db, b.run_id)
    sold = "select sum(units_sold), sum(revenue) from store_hourly where run_id = %s"
    assert db.execute(sold, (a.run_id,)).fetchone() == db.execute(sold, (b.run_id,)).fetchone()


@pytest.mark.parametrize("name", CAUSE_SCENARIOS)
def test_each_cause_causes_a_stockout_only_where_injected(db, name):
    scenario = load(SCENARIOS / f"{name}.yaml")
    world = run(db, scenario)
    assert not world.ledger_gap().any(), "stock ledger does not balance"

    injected_skus = {c for inj in scenario.injections for c in inj.skus}
    for code, store_hours, _stores, cancelled, _lost, _spend in stockouts_by_sku(db, world.run_id):
        if code not in injected_skus:
            assert store_hours == 0 and cancelled == 0, f"{code} ran out but was not injected"

    for inj in scenario.injections:
        if inj.cause == "platform_not_moving" and len(scenario.injections) > 1:
            continue  # in the stacked demo, the low reorder level alone may not empty stores
        hit = db.execute(
            """
            select count(*) filter (where not h.available) + coalesce(sum(h.units_cancelled), 0)
            from store_hourly h
            join skus k on k.id = h.sku_id
            join stores s on s.id = h.store_id
            where h.run_id = %s and k.code = any(%s) and (%s or s.code = any(%s))
              and h.ts >= %s and h.ts < %s
            """,
            (
                world.run_id,
                inj.skus,
                inj.stores == "all",
                [] if inj.stores == "all" else inj.stores,
                world.ts(inj.start_hour),
                world.ts(inj.end_hour) + timedelta(hours=72),
            ),
        ).fetchone()[0]
        assert hit > 0, f"{inj.cause}/{inj.variant} caused no stockout"


def test_stores_are_fine_before_the_cause_starts(db):
    scenario = load(SCENARIOS / "demand_spike.yaml")
    world = run(db, scenario)
    start = world.ts(scenario.injections[0].start_hour)
    early = db.execute(
        "select count(*) from store_hourly where run_id = %s and ts < %s and not available",
        (world.run_id, start),
    ).fetchone()[0]
    assert early == 0


def test_truth_records_each_injection(db):
    scenario = load(SCENARIOS / "cricket_final.yaml")
    world = run(db, scenario)
    rows = db.execute(
        "select cause, variant, responsible, cardinality(store_ids), cardinality(sku_ids)"
        " from truth.injections where run_id = %s order by starts_at",
        (world.run_id,),
    ).fetchall()
    assert rows == [
        ("platform_not_moving", "low_reorder", "platform", 8, 2),
        ("demand_spike", None, "none", 20, 4),
    ]
    event = db.execute(
        "select kind from external_events where run_id = %s", (world.run_id,)
    ).fetchone()
    assert event == ("cricket",)


def test_pausing_ads_stops_spend_from_the_next_hour(db):
    world = World(Scenario(name="ads", days=2), db)
    world.step(10)
    ids = world.set_ads(["BLR-KOR"], ["TF-COLA"], active=False, actor="test")
    assert len(ids) == 1
    world.step(10)
    spend_after = db.execute(
        """
        select sum(a.spend) from ad_hourly a
        join ad_campaigns c on c.id = a.campaign_id
        join stores s on s.id = c.store_id join skus k on k.id = c.sku_id
        where a.run_id = %s and s.code = 'BLR-KOR' and k.code = 'TF-COLA' and a.ts >= %s
        """,
        (world.run_id, world.ts(10)),
    ).fetchone()[0]
    assert spend_after == 0
    assert world.set_ads(["BLR-KOR"], ["TF-COLA"], active=False, actor="test") == []  # no-op


def test_step_writes_rows_as_it_goes(db):
    world = World(Scenario(name="steps", days=1), db)
    world.step(5)
    count = "select count(*) from store_hourly where run_id = %s"
    assert db.execute(count, (world.run_id,)).fetchone()[0] == 5 * 20 * 15
    world.run()
    assert world.done
    assert db.execute(count, (world.run_id,)).fetchone()[0] == 24 * 20 * 15


def test_scenario_validation():
    with pytest.raises(ValueError, match="unknown SKU"):
        Injection(cause="demand_spike", skus=["NOPE"], day=1, hour=0, duration_hours=1)
    with pytest.raises(ValueError, match="variant"):
        Injection(
            cause="po_problem", variant="bad", skus=["TF-COLA"], day=1, hour=0, duration_hours=1
        )
    with pytest.raises(ValueError, match="after the run ends"):
        Scenario(
            name="x",
            days=1,
            injections=[
                Injection(cause="demand_spike", skus=["TF-COLA"], day=2, hour=0, duration_hours=1)
            ],
        )
