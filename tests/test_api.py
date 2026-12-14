import os
import time
from pathlib import Path

import pytest

os.environ["KLINTO_API_TEST_DB"] = "1"  # the API must use the throwaway database in tests

from fastapi.testclient import TestClient  # noqa: E402

from agent.monitor import Monitor  # noqa: E402
from api.app import app  # noqa: E402
from sim.scenario import load  # noqa: E402
from sim.world import World  # noqa: E402

SCENARIOS = Path(__file__).parent.parent / "sim" / "scenarios"


@pytest.fixture
def run_id(db):
    world = World(load(SCENARIOS / "demand_spike.yaml"), db)
    monitor = Monitor(db, world.run_id)
    world.step(4 * 24 - 1)  # to day 4, 23:00: the spike evening, stores out
    monitor.tick()
    db.commit()
    return world.run_id


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def test_overview_shows_stores_and_cases(client, run_id):
    data = client.get(f"/api/runs/{run_id}/overview").json()
    assert len(data["stores"]) == 20
    assert sum(data["counts"].values()) == 20
    assert data["counts"]["out"] > 0
    assert {c["sku_code"] for c in data["cases"]} == {"TF-CHIPS-SALT", "TF-COLA"}


def test_case_detail_links_evidence(client, run_id):
    cases = client.get(f"/api/runs/{run_id}/cases").json()
    detail = client.get(f"/api/cases/{cases[0]['id']}").json()
    assert detail["alerts"] and detail["stores"] and detail["timeline"]
    assert all(a["source_table"] == "store_hourly" for a in detail["alerts"])
    assert detail["cause"] is None
    assert detail["audit"][0]["action"] == "case_opened"


def test_ads_and_insights(client, run_id):
    ads = client.get(f"/api/runs/{run_id}/ads").json()
    assert ads["totals"]["spend"] > ads["totals"]["spend_while_out"] > 0
    insights = client.get(f"/api/runs/{run_id}/insights").json()
    assert insights["fragile_stores"]


def test_unknown_ids_are_404(client, db):
    assert client.get("/api/runs/999999/overview").status_code == 404
    assert client.get("/api/cases/999999").status_code == 404
    assert client.post("/api/live", json={"scenario": "nope"}).status_code == 404


def test_scenarios_listed(client):
    names = {s["name"] for s in client.get("/api/scenarios").json()}
    assert {"baseline", "cricket_final"} <= names


def test_live_run_starts_steps_and_pauses(client, db):
    state = client.post(
        "/api/live", json={"scenario": "delisted", "speed": 24, "jump_to_hour": 30}
    ).json()
    run_id = state["run_id"]
    assert run_id and not state["error"]
    time.sleep(0.6)
    paused = client.post("/api/live/control", json={"paused": True}).json()
    assert paused["paused"]
    sim_now = client.get(f"/api/runs/{run_id}/overview").json()["run"]["sim_now"]
    time.sleep(0.4)
    assert client.get(f"/api/runs/{run_id}/overview").json()["run"]["sim_now"] == sim_now


def test_shuffle_hides_its_answer_until_revealed(client, db):
    names = {s["name"] for s in client.get("/api/scenarios").json()}
    assert "shuffle" in names
    state = client.post("/api/live", json={"scenario": "shuffle", "speed": 24}).json()
    assert state["run_id"] and not state["error"]
    assert state["scenario"] == "shuffle" and state["answer"] is None
    client.post("/api/live/control", json={"paused": True})
    # Nothing the agents or Ask Klinto read names the cause.
    row = db.execute("select scenario from sim_runs where id = %s", (state["run_id"],)).fetchone()
    assert row[0] == "shuffle"
    answer = client.post("/api/live/reveal").json()["answer"]
    assert answer and answer.startswith("It was: ")


def test_overview_has_map_network_and_activity(client, run_id):
    data = client.get(f"/api/runs/{run_id}/overview").json()
    hub = next(w for w in data["warehouses"] if w["owner"] == "platform")
    assert hub["lat"] and hub["lng"]
    assert all(s["target_units"] > 0 for s in data["stores"])
    assert any(s["stock_units"] < s["target_units"] for s in data["stores"])
    assert data["activity"] and data["activity"][0]["actor"] == "monitor"
    assert data["ad_spend_while_out"] > 0  # stores are out while their ads still run
    assert all(t["units"] > 0 for t in data["trucks"])


def test_trucks_on_the_road_after_a_refill_cycle(client, db):
    world = World(load(SCENARIOS / "baseline.yaml"), db)
    world.step(24 + 23)  # day 2, 23:00: the 22:00 trucks are still on the road
    db.commit()
    trucks = client.get(f"/api/runs/{world.run_id}/overview").json()["trucks"]
    assert trucks and all(t["arrives_at"] > t["dispatched_at"] for t in trucks)


def test_log_has_every_action_newest_first(client, run_id):
    log = client.get(f"/api/runs/{run_id}/log").json()
    recent = client.get(f"/api/runs/{run_id}/overview").json()["activity"]
    assert len(log) >= len(recent) and log[: len(recent)] == recent
    assert [e["id"] for e in log] == sorted((e["id"] for e in log), reverse=True)
    assert client.get("/api/runs/999999/log").status_code == 404


def test_agent_counts_add_up_to_the_log(client, run_id):
    counts = client.get(f"/api/runs/{run_id}/agents").json()
    log = client.get(f"/api/runs/{run_id}/log").json()
    assert counts and sum(c["n"] for c in counts) == len(log)
    assert {"actor", "action", "tool", "active", "n"} <= set(counts[0])
    assert client.get("/api/runs/999999/agents").status_code == 404


def test_pulse_pairs_sales_with_forecast(client, run_id):
    rows = client.get(f"/api/runs/{run_id}/pulse").json()
    assert len(rows) == 42
    past = [r for r in rows if r["sold"] is not None]
    ahead = rows[len(past) :]
    assert len(past) == 36 and len(ahead) == 6
    # The fixture's Monitor ran once, at the end, so only the hours ahead have a forecast.
    assert all(r["forecast"] is not None for r in ahead)


def test_insights_heat_daily_and_flow(client, run_id):
    data = client.get(f"/api/runs/{run_id}/insights").json()
    assert data["flow"]["alerts"] >= data["flow"]["cases"] > 0
    assert sum(r["hours_out"] for r in data["heat"]) == sum(d["hours_out"] for d in data["daily"])
