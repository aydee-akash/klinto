"""Learner: repeats fed back into the case file and the platform email, contacts, weekly reports."""

import os
from datetime import UTC, datetime, timedelta

import pytest

os.environ["KLINTO_API_TEST_DB"] = "1"  # the API must use the throwaway database in tests

from fastapi.testclient import TestClient  # noqa: E402
from psycopg.types.json import Jsonb  # noqa: E402

from agent.learn import WEEK, Learner, contacts, find_repeats, markdown, week_start  # noqa: E402
from agent.monitor import Monitor  # noqa: E402
from agent.orchestrator import Orchestrator  # noqa: E402
from agent.signals import Evidence, check_evidence  # noqa: E402
from agent.tools import TIER, Tools  # noqa: E402
from api.app import app  # noqa: E402
from sim.config import TZ  # noqa: E402
from sim.counterparts import Counterparts  # noqa: E402
from sim.scenario import Injection, Scenario  # noqa: E402
from sim.world import World  # noqa: E402

STORES = ["BLR-KOR", "BLR-IND", "BLR-HL", "BLR-BEL", "BLR-WHI", "BLR-BL"]


def cut(day: int) -> Injection:
    return Injection(
        cause="platform_not_moving", variant="low_reorder", skus=["TF-CHIPS-MASALA"],
        stores=STORES, day=day, hour=0, duration_hours=72, params={"factor": 0.25},
    )  # fmt: skip


def run(db, scenario: Scenario) -> World:
    world = World(scenario, db)
    cp = Counterparts(db, world)
    orch = Orchestrator(
        db, world.run_id, Tools(db, world.run_id, world, cp), "rules", "template",
        auto_approve_after=1.0, approver="test-operator",
    )  # fmt: skip
    while not world.done:
        world.step(1)
        cp.tick()
        orch.tick()
    return world


def test_week_starts_on_monday_midnight_in_the_sim_timezone():
    mon = datetime(2026, 11, 2, tzinfo=TZ)
    assert mon.weekday() == 0
    assert week_start(mon) == mon
    assert week_start(mon + timedelta(days=6, hours=23, minutes=59)) == mon
    assert week_start(mon + WEEK) == mon + WEEK
    assert week_start(datetime(2026, 11, 8, 20, 0, tzinfo=TZ)) == mon
    # Sunday 20:00 UTC is already Monday 01:30 in Bengaluru: the next week.
    assert week_start(datetime(2026, 11, 8, 20, 0, tzinfo=UTC)) == mon + WEEK


def test_repeat_cause_is_cited_and_the_email_asks_for_a_lasting_fix(db):
    world = run(db, Scenario(name="t_repeat", seed=14, days=9, injections=[cut(2), cut(6)]))
    rid = world.run_id
    cases = db.execute(
        "select c.id from cases c join skus k on k.id = c.sku_id"
        " where c.run_id = %s and k.code = 'TF-CHIPS-MASALA' order by c.opened_at",
        (rid,),
    ).fetchall()
    assert len(cases) == 2
    first, second = cases[0][0], cases[1][0]

    # The second case's finding says it repeats the first, and cites the first case's finding row.
    signals, fid, summary = db.execute(
        "select signals, id, summary from findings where case_id = %s order by sim_ts, id limit 1",
        (second,),
    ).fetchone()
    assert signals["repeat"]["present"] and signals["repeat"]["value"] == first
    assert f"Repeat of case {first}" in summary
    ev = db.execute(
        "select source_table, source_row_id, claim, cause from evidence"
        " where finding_id = %s and source_table = 'findings'",
        (fid,),
    ).fetchall()
    assert len(ev) == 1 and ev[0][3] == "platform_not_moving"
    earlier = db.execute("select case_id from findings where id = %s", (ev[0][1],)).fetchone()
    assert earlier == (first,)
    assert check_evidence(db, rid, [Evidence(*ev[0][:3])])
    # The first case is no repeat.
    assert not db.execute(
        "select 1 from findings where case_id = %s and signals ? 'repeat'", (first,)
    ).fetchone()
    assert find_repeats(db, rid, first, ["platform_not_moving"]) == []
    assert [r.case_id for r in find_repeats(db, rid, second, ["platform_not_moving"])] == [first]
    assert find_repeats(db, rid, second, ["demand_spike"]) == []

    # Same kinds of action and tiers on both cases: the learning only changes the email's words.
    kinds = {
        cid: {
            (k, t)
            for k, t in db.execute(
                "select kind, tier from actions where case_id = %s and status <> 'superseded'",
                (cid,),
            )
        }
        for cid in (first, second)
    }
    assert kinds[first] == kinds[second]
    assert ("email_platform", "needs_approval") in kinds[second]
    assert all(TIER[k] == t for k, t in kinds[second])
    mails = {
        cid: db.execute(
            "select a.params, m.body from actions a join messages m on m.action_id = a.id"
            " where a.case_id = %s and a.kind = 'email_platform' and m.direction = 'out'"
            " order by a.id limit 1",
            (cid,),
        ).fetchone()
        for cid in (first, second)
    }
    assert "repeat_of" not in mails[first][0] and "lasting" not in mails[first][1]
    params, body = mails[second]
    assert params["repeat_of"]["case_id"] == first
    assert f"our case {first}" in body and "make the change lasting" in body
    assert "Repeat:" not in body  # the earlier finding is not listed as a data row
    # The platform still agrees: the request carries the reorder-level rows it needs.
    assert db.execute(
        "select outcome from messages where action_id in (select id from actions where case_id"
        " = %s) and direction = 'in' order by id limit 1",
        (second,),
    ).fetchone() == ("agreed",)

    # Weekly reports: a full week as the clock crossed Monday, and the partial last week.
    reports = db.execute(
        "select week_start, body, markdown from insights_reports where run_id = %s"
        " order by week_start",
        (rid,),
    ).fetchall()
    start = datetime(2026, 11, 2, tzinfo=TZ)
    assert [r[0] for r in reports] == [start, start + WEEK]
    body, md = reports[0][1], reports[0][2]
    assert not body["partial"] and reports[1][1]["partial"] and reports[1][1]["run_ended"]
    t = body["totals"]
    assert (t["cases_opened"], t["repeat_cases"]) == (2, 1)
    hours_out = db.execute(
        "select count(*) from store_hourly where run_id = %s and ts >= %s and ts < %s"
        " and not available",
        (rid, start, start + WEEK),
    ).fetchone()[0]
    assert t["hours_out"] == hours_out == sum(s["hours_out"] for s in body["fragile_stores"])
    cause = body["causes"][0]
    assert (cause["cause"], cause["cases"], cause["repeats"]) == ("platform_not_moving", 2, 1)
    assert cause["repeat_of"] == [{"case_id": second, "earlier": first}]
    assert body["fragile_skus"][0]["sku"] == "TF-CHIPS-MASALA"
    am = next(c for c in body["contacts"] if c["counterpart"] == "platform_am")
    sent = db.execute(
        "select count(*) from messages where run_id = %s and direction = 'out'", (rid,)
    ).fetchone()[0]
    assert am["requests"] == sent and am["agreed"] == am["replies"] == sent
    assert md == markdown(body)
    assert f"case {second} repeats case {first}" in md
    assert f"{hours_out} hours out of stock" in md


def test_contacts_pair_replies_and_link_recovery(db):
    world = World(Scenario(name="t_contacts", seed=5, days=2), db)
    rid, t0 = world.run_id, world.ts(10)
    case = db.execute(
        "insert into cases (run_id, sku_id, city, opened_at, updated_at)"
        " select %s, id, 'Bengaluru', %s, %s from skus where run_id = %s limit 1 returning id",
        (rid, t0, t0, rid),
    ).fetchone()[0]

    def action(kind, tier, approved_at):
        return db.execute(
            "insert into actions (run_id, case_id, sim_ts, agent, kind, tier, status, title,"
            " params, approved_by, approved_at, executed_at)"
            " values (%s,%s,%s,'resolver',%s,%s,'executed','x','{}',%s,%s,%s) returning id",
            (rid, case, t0, kind, tier, approved_at and "Asha", approved_at,
             approved_at or t0),
        ).fetchone()[0]  # fmt: skip

    def msg(aid, h, direction, to, outcome=None):
        db.execute(
            "insert into messages (run_id, case_id, action_id, sim_ts, direction, counterpart,"
            " subject, body, outcome) values (%s,%s,%s,%s,%s,%s,'s','b',%s)",
            (rid, case, aid, world.ts(h), direction, to, outcome),
        )

    email = action("email_platform", "needs_approval", world.ts(11))
    ticket = action("raise_ticket", "auto", None)
    trucks = action("email_logistics", "needs_approval", world.ts(11))
    msg(email, 12, "out", "platform_am")
    msg(ticket, 10, "out", "platform_am")  # tickets go to platform support
    msg(trucks, 12, "out", "logistics")
    msg(ticket, 11, "in", "platform_am", "declined")
    msg(email, 15, "in", "platform_am", "agreed")
    db.execute(
        "insert into audit_log (run_id, sim_ts, actor, action, case_id, details)"
        " values (%s,%s,'monitor','case_recovered',%s,%s)",
        (rid, world.ts(20), case, Jsonb({})),
    )
    by = {c["counterpart"]: c for c in contacts(db, rid)}
    am, support, logistics = by["platform_am"], by["support"], by["logistics"]
    assert (am["requests"], am["replies"], am["agreed"], am["median_reply_hours"]) == (1, 1, 1, 3)
    assert am["median_hours_approval_to_recovery"] == 9.0  # approved 11:00, back 20:00
    assert (support["requests"], support["declined"], support["median_reply_hours"]) == (1, 1, 1)
    assert support["median_hours_approval_to_recovery"] == 10.0  # sent 10:00, no approval
    assert (logistics["requests"], logistics["replies"], logistics["awaiting_reply"]) == (1, 0, 1)
    # A window counts only the requests sent inside it.
    assert all(c["requests"] == 0 for c in contacts(db, rid, world.ts(13), world.ts(48)))


def test_learner_writes_each_week_once_and_the_last_when_the_run_ends(db):
    world = World(Scenario(name="t_weeks", seed=5, days=9), db)
    rid, start = world.run_id, world.ts(0)
    learner = Learner(db, rid)
    assert learner.tick(start + timedelta(hours=100)) == []
    first = learner.tick(start + WEEK)
    assert len(first) == 1
    assert learner.tick(start + WEEK + timedelta(hours=1)) == []  # written once
    last = learner.tick(start + timedelta(days=9))  # the run is over: the partial week too
    assert len(last) == 1
    body = db.execute("select body from insights_reports where id = %s", last).fetchone()[0]
    assert body["partial"] and body["run_ended"] and body["hours"] == 48
    assert body["totals"]["cases_opened"] == 0
    assert "No stockout cases opened" in markdown(body)
    # A fresh Learner (a restarted process) knows what is already written.
    assert Learner(db, rid).tick(start + timedelta(days=9)) == []
    assert Learner(db, rid).rebuild(start + timedelta(days=9)) == first + last


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def test_report_endpoint_and_contacts_in_insights(client, db):
    world = World(Scenario(name="t_api_report", seed=5, days=9), db)
    monitor = Monitor(db, world.run_id)
    world.step(30)
    monitor.tick()
    db.commit()
    rows = client.get(f"/api/runs/{world.run_id}/report").json()
    # Nothing stored yet: the running week is built on the fly.
    assert len(rows) == 1 and rows[0]["stored"] is False and rows[0]["body"]["partial"]
    assert rows[0]["markdown"].startswith("# Week of Mon 02 Nov 2026")
    Learner(db, world.run_id).rebuild(world.ts(30))
    db.commit()
    rows = client.get(f"/api/runs/{world.run_id}/report").json()
    assert len(rows) == 1 and rows[0]["stored"] is True and rows[0]["id"]
    insights = client.get(f"/api/runs/{world.run_id}/insights").json()
    who = [c["counterpart"] for c in insights["contacts"]]
    assert who == ["platform_am", "logistics", "support"]
    assert "fragile_stores" in insights and "causes" in insights  # existing fields kept
    assert client.get("/api/runs/999999/report").status_code == 404
