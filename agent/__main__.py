"""Run a scenario with the agents watching it.

uv run python -m agent watch sim/scenarios/cricket_final.yaml
uv run python -m agent watch sim/scenarios/cricket_final.yaml --investigator rules --approve-after 1
uv run python -m agent report --run 12     (re)build and print a run's weekly insights reports
uv run python -m agent worker --test-db    Temporal worker for case workflows (TEMPORAL_ADDRESS)
"""

import argparse

from agent import temporal_hooks, tracing
from agent.email_relay import EmailRelay
from agent.learn import Learner
from agent.orchestrator import Orchestrator
from agent.tools import Tools
from agent.workflow_activities import main as run_worker
from db.connection import connect
from sim.counterparts import Counterparts
from sim.scenario import load
from sim.world import World


def watch(scenario_path: str, test_db: bool, method: str, approve_after: float) -> None:
    with connect(test=test_db) as conn:
        world = World(load(scenario_path), conn)
        counterparts = Counterparts(conn, world, llm=method != "rules")
        tools = Tools(conn, world.run_id, world, counterparts, relay=EmailRelay.from_env())
        orch = Orchestrator(
            conn, world.run_id, tools, method, auto_approve_after=approve_after,
            approver="cli-operator",
        )  # fmt: skip
        who = "Claude Sonnet 5.5" if orch.investigator.use_llm else "rules"
        print(f"Run {world.run_id}. Investigator: {who}. Approvals after {approve_after} h.\n")
        names = dict(conn.execute("select id, code from skus where run_id = %s", (world.run_id,)))
        seen_msgs = 0
        while not world.done:
            world.step(1)
            counterparts.tick()
            rep = orch.tick()
            t = f"{rep.now:%a %d %b %H:%M}"
            for case_id in rep.monitor.opened:
                sku = conn.execute("select sku_id from cases where id = %s", (case_id,)).fetchone()
                print(f"{t}  case {case_id} opened: {names[sku[0]]}")
            for fid in rep.findings:
                case_id, summary, method_used = conn.execute(
                    "select case_id, summary, method from findings where id = %s", (fid,)
                ).fetchone()
                print(f"{t}  case {case_id} [{method_used}] {summary}")
            for aid in rep.proposed + rep.executed:
                case_id, title, status, tier = conn.execute(
                    "select case_id, title, status, tier from actions where id = %s", (aid,)
                ).fetchone()
                print(f"{t}  case {case_id}   {status:<9} {tier:<14} {title}")
            for case_id, subject, direction, outcome in conn.execute(
                "select case_id, subject, direction, outcome from messages where run_id = %s"
                " and id > %s order by id",
                (world.run_id, seen_msgs),
            ).fetchall():
                arrow = "->" if direction == "out" else "<-"
                print(
                    f"{t}  case {case_id}   {arrow} {subject}"
                    + (f" ({outcome})" if outcome else "")
                )
            seen_msgs = conn.execute(
                "select coalesce(max(id), 0) from messages where run_id = %s", (world.run_id,)
            ).fetchone()[0]
            if rep.ads.get("paused") or rep.ads.get("resumed"):
                print(f"{t}  ads: {rep.ads['paused']} paused, {rep.ads['resumed']} resumed")
            for case_id in rep.monitor.reopened:
                print(f"{t}  case {case_id} reopened")
            for case_id in rep.monitor.recovered:
                print(f"{t}  case {case_id} recovered")
            for report_id in rep.reports:
                print(f"{t}  weekly insights report {report_id} written")
        temporal_hooks.run_finished(conn, world.run_id)  # no-op unless TEMPORAL_ADDRESS is set
        print(f"\nRun {world.run_id} finished.")


def report(run_id: int, test_db: bool) -> None:
    """Rebuild every weekly report of a run from the app tables and print them."""
    with connect(test=test_db) as conn:
        row = conn.execute("select sim_now from sim_runs where id = %s", (run_id,)).fetchone()
        if row is None:
            raise SystemExit(f"No run {run_id}")
        Learner(conn, run_id).rebuild(row[0])
        conn.commit()
        rows = conn.execute(
            "select markdown from insights_reports where run_id = %s order by week_start",
            (run_id,),
        ).fetchall()
        if not rows:
            print(f"Run {run_id} has not simulated any hours yet.")
        print("\n".join(r[0] for r in rows), end="")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m agent")
    sub = parser.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("watch", help="simulate a scenario hour by hour with the agents running")
    w.add_argument("scenario")
    w.add_argument("--test-db", action="store_true")
    w.add_argument("--investigator", choices=["auto", "rules", "llm"], default="auto")
    w.add_argument(
        "--approve-after", type=float, default=1.0,
        help="hours before a simulated operator approves each proposal",
    )  # fmt: skip
    r = sub.add_parser("report", help="(re)build and print a run's weekly insights reports")
    r.add_argument("--run", type=int, required=True)
    r.add_argument("--test-db", action="store_true")
    k = sub.add_parser("worker", help="run the Temporal worker for case workflows")
    k.add_argument("--test-db", action="store_true")
    args = parser.parse_args()
    if args.cmd == "worker":
        run_worker(args.test_db)
    elif args.cmd == "report":
        report(args.run, args.test_db)
    elif args.cmd == "watch":
        try:
            watch(args.scenario, args.test_db, args.investigator, args.approve_after)
        finally:
            tracing.flush()


if __name__ == "__main__":
    main()
