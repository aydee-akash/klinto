"""Eval harness.

uv run python -m evals run --set ci                    # rules (or Claude when a key is set)
uv run python -m evals run --set full --investigator llm
uv run python -m evals check evals/results/latest-ci-rules.json   # CI gate vs baseline.json
"""

import argparse
import json
import sys
from pathlib import Path

from db.connection import connect
from evals.policies import POLICIES
from evals.runner import report, run_set, save

BASELINE = Path(__file__).resolve().parent / "baseline.json"


def _get(d: dict, dotted: str):
    for part in dotted.split("."):
        if not isinstance(d, dict) or part not in d:
            return None
        d = d[part]
    return d


def _tolerance(x: float) -> float:
    """Rates may wobble by two points; money and counts by 5%."""
    return 0.02 if abs(x) <= 1 else 0.05 * abs(x)


def check(path: str) -> int:
    """Fail when a result is worse than evals/baseline.json.

    The baseline names metrics by dotted path, under "higher" (must not drop) and "lower"
    (must not rise), per set and Investigator method, e.g. "ci-rules".
    """
    result = json.loads(Path(path).read_text())
    key = f"{result['set']}-{'+'.join(result['methods_used'])}"
    base = json.loads(BASELINE.read_text()).get(key)
    if base is None:
        print(f"No baseline for {key}; nothing to check.")
        return 0
    failed = []
    for direction, metrics in base.items():
        for metric, ref in metrics.items():
            got = _get(result, metric)
            if direction == "higher":
                ok = got is not None and got >= ref - _tolerance(ref)
            else:
                ok = got is not None and got <= ref + _tolerance(ref)
            mark = "ok  " if ok else "FAIL"
            print(f"  {mark} {metric}: {got} ({direction} is better, baseline {ref})")
            if not ok:
                failed.append(metric)
    if failed:
        print(f"Eval gate failed on: {', '.join(failed)}")
        return 1
    print("Eval gate passed.")
    return 0


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m evals")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run a scenario set and score it")
    r.add_argument("--set", default="ci", choices=["smoke", "ci", "full"])
    r.add_argument("--investigator", default="auto", choices=["auto", "rules", "llm"])
    r.add_argument("--only", help="run only scenarios whose name contains this")
    r.add_argument("--db", default="eval", choices=["eval", "dev"])
    r.add_argument(
        "--policies", default=",".join(POLICIES), help="comma list: klinto,alert_only,do_nothing"
    )
    r.add_argument(
        "--comms", default="template", choices=["template", "auto", "llm"],
        help="email drafting (template keeps eval runs free; the decision never depends on it)",
    )  # fmt: skip
    c = sub.add_parser("check", help="fail if a result is below evals/baseline.json")
    c.add_argument("result")
    args = p.parse_args()

    if args.cmd == "check":
        sys.exit(check(args.result))
    with connect(eval_db=args.db == "eval") as conn:
        policies = tuple(p for p in args.policies.split(",") if p in POLICIES)
        result = run_set(conn, args.set, args.investigator, policies, args.only, args.comms)
    path = save(result)
    print()
    print(report(result))
    print(f"\nSaved {path}")


if __name__ == "__main__":
    main()
