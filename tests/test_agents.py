"""Investigator, Resolver, Communicator, Ads controller, guardrails and the counterparts."""

import re
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest

from agent.approvals import decide
from agent.investigator import (
    Investigator,
    LlmCause,
    LlmFinding,
    classify_llm,
    classify_rules,
    responsible_for,
)
from agent.optimizer import Need, allocate
from agent.orchestrator import Orchestrator
from agent.resolver import Resolver
from agent.signals import Evidence, check_evidence, gather
from agent.tools import GuardrailError, Tools, check_approver
from sim.counterparts import Counterparts
from sim.scenario import Injection, Scenario, load
from sim.world import World

ROOT = Path(__file__).parent.parent
SCENARIOS = ROOT / "sim" / "scenarios"


def short(name: str, days: int, *injections: Injection, seed: int = 5) -> Scenario:
    return Scenario(name=name, seed=seed, days=days, injections=list(injections))


def run(db, scenario: Scenario, approve_after: float | None = 1.0, hours: int | None = None):
    world = World(scenario, db)
    cp = Counterparts(db, world)
    orch = Orchestrator(
        db, world.run_id, Tools(db, world.run_id, world, cp), "rules", "template",
        auto_approve_after=approve_after, approver="test-operator",
    )  # fmt: skip
    for _ in range(hours or scenario.hours):
        world.step(1)
        cp.tick()
        orch.tick()
    return world, orch


DELISTED = Injection(
    cause="listing_problem", variant="delisted", skus=["TF-PANEER"],
    stores=["BLR-KOR", "BLR-HL", "BLR-SR"], day=2, hour=10, duration_hours=40,
)  # fmt: skip


def test_api_and_agents_never_read_ground_truth():
    for folder in ("agent", "api"):
        for path in (ROOT / folder).rglob("*.py"):
            assert not re.search(r"\btruth\s*\.\s*\w", path.read_text()), path.name


def test_delisting_is_found_ticketed_and_fixed(db):
    world, _ = run(db, short("t_delisted", 4, DELISTED))
    rid = world.run_id
    f = db.execute(
        "select id, primary_cause, variant, responsible from findings where run_id = %s"
        " order by id limit 1",
        (rid,),
    ).fetchone()
    assert f[1:] == ("listing_problem", "delisted", "platform")
    # Every claim points at a row that exists in this run.
    ev = [
        Evidence(t, r, c)
        for t, r, c in db.execute(
            "select source_table, source_row_id, claim from evidence where finding_id = %s", (f[0],)
        )
    ]
    assert ev and check_evidence(db, rid, ev) == ev
    # A ticket went to platform support on its own (auto tier) and support agreed.
    kinds = dict(
        db.execute(
            "select kind, status from actions where run_id = %s and kind = 'raise_ticket'", (rid,)
        ).fetchall()
    )
    assert kinds == {"raise_ticket": "executed"}
    outcome = db.execute(
        "select outcome from messages where run_id = %s and direction = 'in'", (rid,)
    ).fetchone()
    assert outcome == ("agreed",)
    # The listing came back before the injection would have ended by itself, and ads were paused.
    relisted = db.execute(
        "select min(ts) from listings where run_id = %s and status = 'listed' and ts > %s",
        (rid, world.ts(DELISTED.start_hour)),
    ).fetchone()[0]
    assert relisted < world.ts(DELISTED.end_hour)
    paused = db.execute(
        "select count(*) from ad_status_events where run_id = %s and status = 'paused'"
        " and actor = 'ads'",
        (rid,),
    ).fetchone()[0]
    assert paused > 0


def test_needs_approval_waits_for_a_person(db):
    inj = Injection(
        cause="platform_not_moving", variant="dispatch_stalled", skus=["TF-CHIPS-MASALA"],
        stores=["BLR-KOR", "BLR-IND", "BLR-HL"], day=2, hour=0, duration_hours=48,
    )  # fmt: skip
    world, orch = run(db, short("t_stalled", 3, inj), approve_after=None)
    rid = world.run_id
    rows = db.execute(
        "select id, case_id, kind, status, tier from actions where run_id = %s and tier ="
        " 'needs_approval'",
        (rid,),
    ).fetchall()
    # Nobody approved, so nothing ran (an older proposal may be superseded by a newer finding).
    assert {r[3] for r in rows} <= {"proposed", "superseded"}
    rows = [r for r in rows if r[3] == "proposed"]
    assert rows
    assert not db.execute("select 1 from messages where run_id = %s", (rid,)).fetchone()
    case_id = rows[0][1]
    assert db.execute("select status from cases where id = %s", (case_id,)).fetchone()[0] == (
        "awaiting_approval"
    )
    # Agents cannot approve; a person can, and the email goes out on the next hour.
    with pytest.raises(GuardrailError):
        decide(db, case_id, "resolver")
    assert decide(db, case_id, "Asha")
    world.step(1)
    orch.tick()
    sent = db.execute(
        "select counterpart, subject from messages where run_id = %s and direction = 'out'", (rid,)
    ).fetchall()
    assert sent and sent[0][0] == "platform_am"
    approved = db.execute(
        "select approved_by from actions where id = %s", (rows[0][0],)
    ).fetchone()[0]
    assert approved == "Asha"


def test_unapproved_action_cannot_execute(db):
    world = World(short("t_guard", 2), db)
    case = db.execute(
        "insert into cases (run_id, sku_id, city, opened_at, updated_at)"
        " select %s, id, 'Bengaluru', %s, %s from skus where run_id = %s limit 1 returning id",
        (world.run_id, world.ts(0), world.ts(0), world.run_id),
    ).fetchone()[0]
    insert = (
        "insert into actions (run_id, case_id, sim_ts, agent, kind, tier, status, title, params)"
        " values (%s,%s,%s,'resolver','urgent_shipment','needs_approval',%s,'x','{}')"
    )
    # The database refuses an approval without an approver...
    with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
        db.execute(insert, (world.run_id, case, world.ts(0), "approved"))
    # ...and the executor refuses to run a proposal no person approved.
    db.execute(insert, (world.run_id, case, world.ts(0), "proposed"))
    resolver = Resolver(db, world.run_id, Tools(db, world.run_id, world))
    with pytest.raises(GuardrailError):
        resolver._execute(world.ts(0), ("proposed",))


def test_tool_allowlist_and_approvers():
    tools = Tools(None, 0, None)
    for agent, tool in [
        ("monitor", "set_ads"),
        ("investigator", "send_email"),
        ("ads", "urgent_shipment"),
    ]:
        with pytest.raises(GuardrailError):
            tools._gate(agent, tool)
    tools._gate("ads", "set_ads")
    for name in ("", "  ", "investigator", "Resolver", "system"):
        with pytest.raises(GuardrailError):
            check_approver(name)
    assert check_approver(" Asha ") == "Asha"


def test_responsibility():
    assert responsible_for(["demand_spike"]) == "none"
    assert responsible_for(["demand_spike", "platform_not_moving"]) == "platform"
    assert responsible_for(["short_shipment", "listing_problem"]) == "shared"


def test_optimizer_uses_the_near_dc_first_and_shares_the_truck():
    plan = allocate(
        [
            Need("A", 500, 40.0, 100, {"brand": 400, "brand_alt": 1000}),
            Need("B", 0, 40.0, 100, {"brand": 400, "brand_alt": 1000}),
        ]
    )
    assert plan == {"A": {"brand": 350, "brand_alt": 150}}  # Bengaluru keeps half a day back


def _fake_client(parsed=None, error=None):
    def parse(**kw):
        if error:
            raise error
        return SimpleNamespace(
            stop_reason="end_turn",
            parsed_output=parsed,
            model="claude-sonnet-5-5",
            usage=SimpleNamespace(input_tokens=10, output_tokens=5),
        )

    return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(parse=parse)))


def test_llm_answer_is_checked_against_the_evidence(db):
    world = World(short("t_llm", 4, DELISTED), db)
    from agent.monitor import Monitor

    monitor = Monitor(db, world.run_id)
    for _ in range(2 * 24 + 6):
        world.step(1)
        r = monitor.tick()
    case_id = db.execute("select id from cases where run_id = %s", (world.run_id,)).fetchone()[0]
    facts = gather(db, case_id, r.now)
    parsed = LlmFinding(
        summary="Delisted in three stores.",
        causes=[
            LlmCause(
                cause="listing_problem",
                variant="delisted",
                confidence=0.93,
                evidence_ids=["E1", "E999"],
                explanation="Listing rows show delisted.",
            ),  # fmt: skip
            LlmCause(
                cause="short_shipment",
                variant=None,
                confidence=0.7,
                evidence_ids=["E404"],
                explanation="Made up.",
            ),  # fmt: skip
        ],
    )
    f = classify_llm(db, facts, _fake_client(parsed))
    assert [c.cause for c in f.causes] == ["listing_problem"]  # no valid evidence: dropped
    assert all(e.table in ("listings", "alerts", "warehouse_hourly") for e in f.causes[0].evidence)

    inv = Investigator(db, world.run_id, "llm", client=_fake_client(error=RuntimeError("down")))
    fid = inv.investigate(case_id, r.now)
    method, cause = db.execute(
        "select method, primary_cause from findings where id = %s", (fid,)
    ).fetchone()
    assert (method, cause) == ("rules", "listing_problem")
    assert classify_rules(facts).primary.cause == "listing_problem"


def test_counterparts_need_evidence_and_check_the_facts(db):
    world = World(load(SCENARIOS / "low_reorder.yaml"), db)
    world.step(3 * 24)  # reorder levels have been cut since day 3, 00:00
    cp = Counterparts(db, world)
    case = db.execute(
        "insert into cases (run_id, sku_id, city, opened_at, updated_at)"
        " select %s, id, 'Bengaluru', %s, %s from skus where run_id = %s and code = %s"
        " returning id",
        (world.run_id, world.ts(72), world.ts(72), world.run_id, "TF-CHIPS-MASALA"),
    ).fetchone()[0]
    vague = {"subject": "Restock please", "body": "Please restock.", "sku": "TF-CHIPS-MASALA"}
    cp.receive_email(world.ts(72), case, None, "platform_am", vague)
    specific = {
        "subject": "Reorder levels", "body": "...", "request": "raise_reorder_levels",
        "sku": "TF-CHIPS-MASALA", "stores": ["BLR-KOR", "BLR-JAY"],
        "evidence": [{"table": "reorder_levels", "row_id": 1, "claim": "cut"}],
    }  # fmt: skip
    cp.receive_email(world.ts(72), case, None, "platform_am", specific)
    world.step(12)
    cp.tick()
    outcomes = [
        r[0]
        for r in db.execute(
            "select outcome from messages where case_id = %s and direction = 'in' order by id",
            (case,),
        )
    ]
    assert outcomes == ["needs_more", "agreed"]
    k, kor, jay = (
        world.sku_index["TF-CHIPS-MASALA"],
        world.store_index["BLR-KOR"],
        world.store_index["BLR-JAY"],
    )
    assert world.rop[kor, k] == world.base_rop[kor, k]  # restored where it had been cut
    assert world.rop[jay, k] == world.base_rop[jay, k]  # never cut: untouched
