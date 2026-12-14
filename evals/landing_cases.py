"""Write the landing page's real case per cause from the last scored CI eval run.

uv run python -m evals.landing_cases

Reads evals/results/latest-ci-rules.json and the eval database it was run against, picks one
case per cause that was scored with the right cause, and writes
web/src/components/landing/cause-cases.ts: hourly rows around the case and the hours at which the
agents acted. Only the agents' own rows are
read (no ground truth). Run it right after `python -m evals run --set ci` so the ids still match.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import psycopg

from api import queries as q
from db.connection import database_url

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "evals" / "results" / "latest-ci-rules.json"
OUT = ROOT / "web" / "src" / "components" / "landing" / "cause-cases.ts"

# The landing tab, the scenario to take the case from, and the two lines to draw (first solid).
PICK = {
    "short": ("short_shipment", [("hub_stock", "Platform hub"), ("store_stock", "Store shelves")]),
    "po": ("po_unfilled", [("hub_stock", "Platform hub"), ("store_stock", "Store shelves")]),
    "platform": ("low_reorder", [("hub_stock", "Platform hub"), ("store_stock", "Store shelves")]),
    "spike": ("demand_spike", [("units_sold", "Sold"), ("forecast", "Forecast")]),
    "listing": ("delisted", [("stores_out", "Stores where it cannot be bought")]),
    "rejected": ("rejection", [("hub_stock", "Platform hub"), ("store_stock", "Store shelves")]),
}
NOT_A_FIX = {"pause_ads", "resume_ads", "update_forecast"}

HEADER = """\
// One real case per cause, from the scored CI eval run of {date} (klinto_eval,
// evals/results/latest-ci-rules.json, {method} investigator; each one scored with the right cause).
// Written by `uv run python -m evals.landing_cases`: rerun it instead of editing numbers by hand.
// Hourly rows come from the case's own data (store_hourly, warehouse_hourly, forecasts) from
// 10 hours before it opened to 6 hours after it closed. `open` is the index range it was open.
// `out` is how many of the platform's `city` stores had none on the shelf in each hour.
// `steps` are hours after the case opened, from its audit log and executed actions.
// `fix` is the first executed fix; `fixWait` is the hours from drafting it to the test run's
// simulated approval (null when it ran on its own).

export type CauseCase = {{
  run: number;
  scenario: string;
  case: number;
  sku: string;
  stores: number;
  confidence: number;
  fix: string | null;
  fixTier: "auto" | "needs_approval" | null;
  fixWait: number | null;
  open: [number, number];
  out: (number | null)[];
  city: number;
  series: {{ label: string; values: (number | null)[] }}[];
  times: string[];
  steps: [string, number][];
}};

export const CAUSE_CASES: Record<string, CauseCase> = """


def _forecast(conn, run_id: int, sku_id: int, start, end) -> dict:
    """The city forecast for each hour, as the latest refit made before that hour had it."""
    rows = conn.execute(
        "select made_at, ts, sum(units)::float from forecasts"
        " where run_id = %s and sku_id = %s and ts between %s and %s group by 1, 2",
        (run_id, sku_id, start, end),
    ).fetchall()
    out = {}
    for made, ts, units in sorted(rows):
        if made <= ts:
            out[ts] = round(units, 1)
    return out


def build(conn, results: dict) -> dict:
    out = {}
    for key, (scenario, series) in PICK.items():
        run = next(
            r for r in results["runs"] if r["policy"] == "klinto" and r["scenario"] == scenario
        )
        right = [c for c in run["cases"] if c.get("primary_correct") and len(c["predicted"]) == 1]
        best = None
        for c in right:
            d = q.case_detail(conn, c["case_id"])
            if d and d["scenario"] == scenario and d.get("cause") and d["recovered_at"]:
                best = (c, d)
                break
        if best is None:
            raise SystemExit(f"no scored, recovered case for {scenario}: rerun the ci evals first")
        c, d = best
        opened, back = d["opened_at"], d["recovered_at"]
        start, end = opened - timedelta(hours=10), back + timedelta(hours=6)
        rows = [t for t in d["timeline"] if start <= t["ts"] <= end]
        if any(k == "forecast" for k, _ in series):
            fc = _forecast(conn, d["run_id"], d["sku_id"], start, end)
            for t in rows:
                t["forecast"] = fc.get(t["ts"])

        def hours(ts, opened=opened) -> int:
            return round((ts - opened).total_seconds() / 3600)

        done = sorted(
            (a for a in d["actions"] if a["status"] == "executed"), key=lambda a: a["executed_at"]
        )
        ads = next((a for a in done if a["kind"] == "pause_ads"), None)
        fix = next((a for a in done if a["kind"] not in NOT_A_FIX), None)
        first_cause = min(e["sim_ts"] for e in d["audit"] if e["action"] == "cause_found")
        steps = [("Spotted", 0), ("Cause named", hours(first_cause))]
        if fix:
            steps.append(("Fix sent", hours(fix["executed_at"])))
        if ads:
            steps.append(("Ads paused", hours(ads["executed_at"])))
        steps.append(("Back in stock", hours(back)))
        steps.sort(key=lambda s: s[1])  # stable: ties keep the order above
        out[key] = {
            "run": run["run_id"],
            "scenario": scenario,
            "case": c["case_id"],
            "sku": d["sku_name"],
            "stores": c["stores"],
            "confidence": c["confidence"],
            "fix": fix["title"] if fix else None,
            "fixTier": fix["tier"] if fix else None,
            "fixWait": (
                round((fix["approved_at"] - fix["sim_ts"]).total_seconds() / 3600)
                if fix and fix["approved_at"]
                else None
            ),
            "open": [hours(opened) - hours(start), hours(back) - hours(start)],
            "out": [t.get("stores_out") for t in rows],
            "city": conn.execute(
                "select count(*) from stores where run_id = %s and platform = %s",
                (d["run_id"], d.get("platform") or "swiftcart"),
            ).fetchone()[0],
            "series": [{"label": label, "values": [t.get(k) for t in rows]} for k, label in series],
            "times": [t["ts"].strftime("%a %H:%M") for t in rows],
            "steps": steps,
        }
    return out


def main() -> None:
    results = json.loads(RESULTS.read_text())
    with psycopg.connect(database_url(eval_db=True)) as conn:
        cases = build(conn, results)
    date = results["finished_at"][:10]
    body = json.dumps(cases, indent=2, ensure_ascii=False)
    OUT.write_text(
        HEADER.format(date=date, method="/".join(results["methods_used"])) + body + ";\n"
    )
    print(
        f"wrote {OUT.relative_to(ROOT)}: "
        + ", ".join(f"{k} case {v['case']}" for k, v in cases.items())
    )


if __name__ == "__main__":
    main()
