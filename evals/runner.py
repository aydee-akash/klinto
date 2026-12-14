"""Run scenarios under each policy, score them, and save the results to evals/results/."""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path

import psycopg

from agent.investigator import MODEL
from db.migrate import migrate
from evals.catalog import scenarios
from evals.policies import ALERT_ONLY_DELAY_HOURS, APPROVAL_DELAY_HOURS, POLICIES, Runner
from evals.score import outcomes, score_run, summarize
from sim.scenario import Scenario
from sim.world import World

RESULTS = Path(__file__).resolve().parent / "results"


def run_one(conn, scenario: Scenario, policy: str, investigator: str, comms: str) -> dict:
    t0 = time.monotonic()
    world = World(scenario, conn)
    runner = Runner(conn, world, policy, investigator, comms)
    while not world.done:
        runner.step()
    conn.commit()
    scored = score_run(conn, world.run_id)
    return {
        "scenario": scenario.name,
        "policy": policy,
        "seconds": round(time.monotonic() - t0, 1),
        **scored,
        "outcomes": outcomes(conn, world.run_id, scored),
    }


def _totals(rows: list[dict]) -> dict:
    hours = sorted(r["median_hours_to_recover"] for r in rows if r["median_hours_to_recover"])
    return {
        "lost_units": sum(r["lost_units"] for r in rows),
        "lost_revenue": sum(r["lost_revenue"] for r in rows),
        "ad_spend_while_out": sum(r["ad_spend_while_out"] for r in rows),
        "median_hours_to_recover": hours[len(hours) // 2] if hours else None,
        "wrong_actions": sum(r["wrong_actions"] for r in rows),
        "wrong_platform_actions": sum(r.get("wrong_platform_actions", 0) for r in rows),
        "actions_on_noise_cases": sum(r["actions_on_noise_cases"] for r in rows),
    }


def run_set(
    conn: psycopg.Connection,
    name: str,
    investigator: str,
    policies: tuple[str, ...] = POLICIES,
    only: str | None = None,
    comms: str = "template",
) -> dict:
    migrate(conn)
    todo = [s for s in scenarios(name) if not only or only in s.name]
    per_policy: dict[str, list[dict]] = {p: [] for p in policies}
    for i, sc in enumerate(todo, 1):
        line = [f"[{i}/{len(todo)}] {sc.name:<26}"]
        for policy in policies:
            r = run_one(conn, sc, policy, investigator, comms)
            per_policy[policy].append(r)
            o = r["outcomes"]
            line.append(f"{policy} lost ₹{o['lost_revenue']:>7,}")
            if policy == "klinto":
                s = summarize([r])
                line.append(f"cause {_pct(s['cause_accuracy'])}")
        print("  ".join(line), flush=True)

    klinto = per_policy.get("klinto", [])
    methods = {c.get("method") for r in klinto for c in r["cases"] if c.get("method")}
    totals = {p: _totals([r["outcomes"] for r in rs]) for p, rs in per_policy.items()}
    comparison = {}
    if "do_nothing" in totals:
        base = totals["do_nothing"]
        for p in policies:
            if p != "do_nothing":
                comparison[f"{p}_recovered_vs_do_nothing"] = {
                    "revenue": base["lost_revenue"] - totals[p]["lost_revenue"],
                    "units": base["lost_units"] - totals[p]["lost_units"],
                }
    if "klinto" in totals and "alert_only" in totals:
        a, k = totals["alert_only"], totals["klinto"]
        comparison["klinto_recovered_vs_alert_only"] = {
            "revenue": a["lost_revenue"] - k["lost_revenue"],
            "units": a["lost_units"] - k["lost_units"],
        }
        comparison["klinto_ad_saved_vs_alert_only"] = (
            a["ad_spend_while_out"] - k["ad_spend_while_out"]
        )
    by_cause: dict[str, dict] = {}
    for p, rs in per_policy.items():
        for r in rs:
            causes = sorted({i["cause"] for i in r["injections"]}) or ["none"]
            key = "+".join(causes)
            slot = by_cause.setdefault(key, {})
            slot[p] = slot.get(p, 0) + r["outcomes"]["lost_revenue"]
    return {
        "set": name,
        "only": only,
        "investigator": investigator,
        "methods_used": sorted(methods),
        "model": MODEL if "llm" in methods else None,
        "policies": list(policies),
        "approval_delay_hours": APPROVAL_DELAY_HOURS,
        "alert_only_delay_hours": ALERT_ONLY_DELAY_HOURS,
        "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "summary": summarize(klinto) if klinto else None,
        "outcomes": totals,
        "comparison": comparison,
        "lost_revenue_by_cause": by_cause,
        "runs": [r for rs in per_policy.values() for r in rs],
    }


def save(result: dict) -> Path:
    RESULTS.mkdir(exist_ok=True)
    stamp = result["finished_at"].replace(":", "").replace("-", "")[:15]
    tag = f"{result['set']}-{'+'.join(result['methods_used']) or result['investigator']}"
    if result.get("only"):  # a partial run never replaces the latest full result
        tag += f"-only-{result['only']}"
    path = RESULTS / f"{tag}-{stamp}.json"
    text = json.dumps(result, indent=1, default=str)
    path.write_text(text)
    if not result.get("only"):
        (RESULTS / f"latest-{tag}.json").write_text(text)
    return path


def _pct(x: float | None) -> str:
    return "  n/a" if x is None else f"{x:>5.0%}"


def report(result: dict) -> str:
    lines = [
        f"Set {result['set']}, investigator {'+'.join(result['methods_used']) or '-'}"
        + (f" ({result['model']})" if result["model"] else "")
    ]
    s = result["summary"]
    if s:
        lines += [
            f"  scenarios {s['scenarios']}, injections {s['injections']}"
            f" (detected {s['detected_injections']}), cases {s['cases']}"
            f" ({s['scored_cases']} scored, {s['noise_cases']} noise)",
            f"  cause accuracy        {_pct(s['cause_accuracy'])}",
            f"  first finding         {_pct(s['first_finding_accuracy'])}",
            f"  all causes right      {_pct(s['all_causes_accuracy'])}",
            f"  variant               {_pct(s['variant_accuracy'])}",
            f"  responsible           {_pct(s['responsible_accuracy'])}",
            f"  wrong blame           {s['wrong_blame']:>5}",
            "  by cause:",
        ]
        for cause, b in s["by_cause"].items():
            lines.append(
                f"    {cause:<22} {b['cases']:>3} cases  primary {_pct(b['primary_accuracy'])}"
                f"  found {_pct(b['found'])}  variant {_pct(b['variant_accuracy'])}"
            )
    lines.append("  outcomes on the injected products:")
    for p, t in result["outcomes"].items():
        lines.append(
            f"    {p:<11} lost ₹{t['lost_revenue']:>9,}  ({t['lost_units']:>6,} units)"
            f"  ad spend while out ₹{t['ad_spend_while_out']:>7,}"
            f"  median hours to recover {t['median_hours_to_recover']}"
            f"  wrong actions {t['wrong_actions']}"
        )
    for k, v in result["comparison"].items():
        lines.append(f"  {k}: {v}")
    return "\n".join(lines)
