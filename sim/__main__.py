"""Run a scenario: uv run python -m sim run sim/scenarios/cricket_final.yaml"""

import argparse

from db.connection import connect
from sim.report import print_summary
from sim.scenario import load
from sim.world import World


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m sim")
    sub = parser.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="simulate a scenario and write it to the database")
    run.add_argument("scenario", help="path to a scenario YAML file")
    run.add_argument("--days", type=int, help="override the scenario's number of days")
    run.add_argument("--test-db", action="store_true", help="use TEST_DATABASE_URL")
    args = parser.parse_args()

    scenario = load(args.scenario)
    if args.days:
        scenario = scenario.model_copy(update={"days": args.days})
    with connect(test=args.test_db) as conn:
        world = World(scenario, conn)
        world.run()
        gap = world.ledger_gap()
        if gap.any():
            raise SystemExit(f"Stock ledger does not balance: {gap.tolist()}")
        print_summary(conn, world.run_id)


if __name__ == "__main__":
    main()
