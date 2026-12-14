import re
from datetime import timedelta
from pathlib import Path

import pytest

from agent.monitor import REOPEN_WITHIN_HOURS, Monitor
from sim.scenario import load
from sim.world import World

ROOT = Path(__file__).parent.parent
SCENARIOS = ROOT / "sim" / "scenarios"
CAUSE_SCENARIOS = sorted(p.stem for p in SCENARIOS.glob("*.yaml") if p.stem != "baseline")


def watch(db, name: str) -> World:
    world = World(load(SCENARIOS / f"{name}.yaml"), db)
    monitor = Monitor(db, world.run_id)
    while not world.done:
        world.step(1)
        monitor.tick()
    return world


def cases_by_sku(db, run_id: int, platform: str | None = None) -> dict[str, list[tuple]]:
    """Cases per product; with two platforms each platform has its own cases for a product."""
    out: dict[str, list[tuple]] = {}
    for code, case_id, opened_at, recovered_at in db.execute(
        "select k.code, c.id, c.opened_at, c.recovered_at from cases c"
        " join skus k on k.id = c.sku_id"
        " where c.run_id = %s and (%s::text is null or c.platform = %s)"
        " order by c.opened_at",
        (run_id, platform, platform),
    ):
        out.setdefault(code, []).append((case_id, opened_at, recovered_at))
    return out


def test_no_cases_in_normal_operations(db):
    world = watch(db, "baseline")
    assert cases_by_sku(db, world.run_id) == {}
    refits = db.execute(
        "select count(*) from audit_log where run_id = %s and action = 'forecast_refit'",
        (world.run_id,),
    ).fetchone()[0]
    assert refits == 10  # each midnight from day 2 through the run's final midnight


@pytest.mark.parametrize("name", CAUSE_SCENARIOS)
def test_each_injected_problem_is_grouped_into_cases(db, name):
    """One case per episode: a relapse within REOPEN_WITHIN_HOURS reopens the case, so a second
    case for the same product only opens after it has been fine for longer than that."""
    scenario = load(SCENARIOS / f"{name}.yaml")
    world = watch(db, name)
    for inj in scenario.injections:
        platform = None if inj.platform == "all" else inj.platform
        cases = cases_by_sku(db, world.run_id, platform)
        for code in inj.skus:
            assert code in cases, f"{code} never got a case"
            for (_, _, prev_recovered), (_, opened, _) in zip(
                cases[code], cases[code][1:], strict=False
            ):
                assert prev_recovered is not None, f"{code}: two cases open at once"
                assert opened - prev_recovered > timedelta(hours=REOPEN_WITHIN_HOURS)
            first_opened = cases[code][0][1]
            earliest_start = min(
                world.ts(i.start_hour) for i in scenario.injections if code in i.skus
            )
            assert first_opened >= earliest_start - timedelta(hours=6)


def test_alerts_point_at_real_rows(db):
    world = watch(db, "cricket_final")
    orphans = db.execute(
        """
        select count(*) from alerts a
        left join store_hourly h
          on h.id = a.source_row_id and h.store_id = a.store_id and h.sku_id = a.sku_id
        where a.run_id = %s and (a.source_table <> 'store_hourly' or h.id is null)
        """,
        (world.run_id,),
    ).fetchone()[0]
    assert orphans == 0
    predicted = db.execute(
        "select count(*) from alerts where run_id = %s and kind = 'predicted'", (world.run_id,)
    ).fetchone()[0]
    assert predicted > 0


def test_cases_recover_after_stock_returns(db):
    world = watch(db, "delisted")
    status, opened_at, recovered_at = db.execute(
        "select status, opened_at, recovered_at from cases where run_id = %s", (world.run_id,)
    ).fetchone()
    assert status == "recovered"
    assert recovered_at - opened_at >= timedelta(hours=48)  # delisted for 48 hours


def test_forecast_tracks_city_demand(db):
    world = watch(db, "baseline")
    error = db.execute(
        """
        select abs(sum(f.units) - sum(h.units_sold)) / sum(h.units_sold)
        from forecasts f
        join store_hourly h on h.store_id = f.store_id and h.sku_id = f.sku_id and h.ts = f.ts
        where f.run_id = %s and f.ts < f.made_at + interval '24 hours'
        """,
        (world.run_id,),
    ).fetchone()[0]
    assert error < 0.1


def test_agent_code_never_reads_ground_truth():
    """No agent module may reference a table in the truth schema (truth.<table>)."""
    for path in (ROOT / "agent").rglob("*.py"):
        assert not re.search(r"\btruth\s*\.\s*\w", path.read_text()), path.name
