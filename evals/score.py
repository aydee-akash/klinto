"""Score one finished run against the injected ground truth. Only evals may read `truth`.

A case matches an injection when it is about one of the injected products, at least one of its
alerting stores is among the injected stores, and the case was open at some point between the
injection's start and 72 hours after its end (upstream causes take days to empty a shelf).
A case that matches no injection is a "noise" case: a stockout the simulator's ordinary
randomness produced.

Platforms: a case is one SKU on one platform; its stores belong to that platform, so it matches
only injections on that platform (or on every platform). Responsibility is right only if, when a
platform is to blame, the finding names that platform. An action on the wrong platform (emailing
or ticketing a platform that has nothing to do with the case, shipping to the wrong hub, chasing
the wrong platform's POs) is a wrong action, counted also as `wrong_platform_actions`.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

import psycopg

from agent.investigator import RESPONSIBLE, responsible_for

MATCH_AFTER_END = timedelta(hours=72)
ALL_PLATFORMS = "all"


def score_run(conn: psycopg.Connection, run_id: int) -> dict:
    injections = conn.execute(
        """
        select id, cause, variant, responsible, sku_ids, store_ids, starts_at, ends_at, platform
        from truth.injections where run_id = %s order by id
        """,
        (run_id,),
    ).fetchall()
    cases = conn.execute(
        """
        select c.id, c.sku_id, k.code, c.opened_at,
               coalesce(c.recovered_at, r.starts_at + make_interval(hours => r.hours)) as ends,
               array_agg(distinct a.store_id) as stores, c.platform
        from cases c join skus k on k.id = c.sku_id join alerts a on a.case_id = c.id
        join sim_runs r on r.id = c.run_id
        where c.run_id = %s group by c.id, k.code, r.starts_at, r.hours order by c.id
        """,
        (run_id,),
    ).fetchall()
    findings = defaultdict(list)
    for row in conn.execute(
        """
        select case_id, sim_ts, method, primary_cause, variant, responsible, confidence, causes,
               usage, responsible_platform
        from findings where run_id = %s order by case_id, sim_ts, id
        """,
        (run_id,),
    ).fetchall():
        findings[row[0]].append(row[1:])

    out_cases = []
    detected = set()
    for case_id, sku_id, sku_code, opened, ends, stores, platform in cases:
        matched = [
            inj
            for inj in injections
            if sku_id in inj[4]
            and set(stores) & set(inj[5])
            and inj[6] <= ends
            and opened <= inj[7] + MATCH_AFTER_END
        ]
        detected.update(inj[0] for inj in matched)
        truth_causes = sorted({inj[1] for inj in matched})
        truth_variants = {inj[1]: inj[2] for inj in matched}
        truth_resp = (
            responsible_for(truth_causes) if matched else None  # noise: no one injected anything
        )
        # Platforms the injected causes hit (one aimed at every platform hit this case's), and
        # the ones to blame (where a platform-side cause was injected).
        on = {platform if inj[8] == ALL_PLATFORMS else inj[8] for inj in matched}
        blame = {
            platform if inj[8] == ALL_PLATFORMS else inj[8]
            for inj in matched
            if RESPONSIBLE.get(inj[1]) == "platform"
        }
        fs = findings.get(case_id, [])
        row = {
            "case_id": case_id,
            "sku": sku_code,
            "opened_at": opened.isoformat(),
            "stores": len(stores),
            "truth": truth_causes,
            "truth_variants": truth_variants,
            "truth_responsible": truth_resp,
            "investigations": len(fs),
            "platform": platform,
            "truth_platforms": sorted(on),
            "truth_platform_blamed": sorted(blame),
        }
        if fs:
            first, last = fs[0], fs[-1]
            pred = [c["cause"] for c in last[6]]
            row |= {
                "method": last[1],
                "predicted": pred,
                "primary": last[2],
                "variant": last[3],
                "responsible": last[4],
                "confidence": last[5],
                "first_primary": first[2],
                "primary_correct": last[2] in truth_causes if matched else None,
                "first_correct": first[2] in truth_causes if matched else None,
                "all_correct": sorted(set(pred)) == truth_causes if matched else None,
                "variant_correct": (
                    last[3] == truth_variants.get(last[2])
                    if matched and last[2] in truth_variants
                    else None
                ),
                "responsible_platform": last[8],
                "responsible_correct": (
                    last[4] == truth_resp and (not blame or last[8] in blame) if matched else None
                ),
                "platform_correct": (last[8] in blame) if matched and blame else None,
                "wrong_blame": bool(matched and {last[4], truth_resp} == {"brand", "platform"}),
                "hours_to_cause": next(
                    (
                        (f[0] - opened).total_seconds() / 3600
                        for f in fs
                        if matched and f[2] in truth_causes
                    ),
                    None,
                ),
                "tokens": sum(
                    (f[7] or {}).get("input_tokens", 0) + (f[7] or {}).get("output_tokens", 0)
                    for f in fs
                ),
            }
        out_cases.append(row)

    missed = [{"cause": inj[1], "variant": inj[2]} for inj in injections if inj[0] not in detected]
    return {
        "run_id": run_id,
        "injections": [
            {"cause": i[1], "variant": i[2], "responsible": i[3]}
            | ({"platform": i[8]} if i[8] != "swiftcart" else {})
            for i in injections
        ],
        "cases": out_cases,
        "missed_injections": missed,
    }


# Which causes each kind of action is the right response to (ads are right for any stockout).
FITS = {
    "urgent_shipment": {"short_shipment", "po_problem", "warehouse_rejection", "demand_spike"},
    "chase_po": {"po_problem"},
    "email_logistics": {"po_problem"},
    "flag_batch": {"warehouse_rejection"},
    "email_platform": {"platform_not_moving", "demand_spike"},
    "raise_ticket": {"listing_problem"},
    "update_forecast": {"demand_spike"},
}


def outcomes(conn: psycopg.Connection, run_id: int, scored: dict) -> dict:
    """Business results of one run, on the injected products.

    scored: the output of score_run for the same run (for each case's true causes).
    """
    rows = conn.execute("select sku_ids from truth.injections where run_id = %s", (run_id,))
    skus = sorted({k for (ks,) in rows for k in ks})
    lost = conn.execute(
        """
        select coalesce(sum(d.lost), 0), coalesce(sum(d.lost * k.mrp * 0.95), 0)::float
        from truth.demand_hourly d join skus k on k.id = d.sku_id
        where d.run_id = %s and d.sku_id = any(%s)
        """,
        (run_id, skus),
    ).fetchone()
    waste = conn.execute(
        """
        select coalesce(sum(a.spend), 0)::float
        from ad_hourly a
        join ad_campaigns c on c.id = a.campaign_id
        join store_hourly h on h.store_id = c.store_id and h.sku_id = c.sku_id and h.ts = a.ts
        where a.run_id = %s and c.sku_id = any(%s) and not h.available
        """,
        (run_id, skus),
    ).fetchone()[0]
    ends = conn.execute(
        "select starts_at + make_interval(hours => hours) from sim_runs where id = %s", (run_id,)
    ).fetchone()[0]
    truth = {c["case_id"]: set(c["truth"]) for c in scored["cases"]}
    truth_on = {c["case_id"]: set(c.get("truth_platforms", [])) for c in scored["cases"]}
    times = []
    for case_id, opened, recovered in conn.execute(
        "select id, opened_at, recovered_at from cases where run_id = %s", (run_id,)
    ):
        if truth.get(case_id):
            times.append(((recovered or ends) - opened).total_seconds() / 3600)
    wrong, noise_actions, by_kind, wrong_platform = [], 0, {}, 0
    for case_id, kind, title, params, case_platform in conn.execute(
        "select a.case_id, a.kind, a.title, a.params, c.platform from actions a"
        " join cases c on c.id = a.case_id where a.run_id = %s and a.status = 'executed'"
        " order by a.id",
        (run_id,),
    ):
        by_kind[kind] = by_kind.get(kind, 0) + 1
        if kind not in FITS:
            continue
        t = truth.get(case_id)
        # The platform the action went to (its hub, its people, its POs).
        target = (params or {}).get("platform") or case_platform
        if not t:
            noise_actions += 1
        elif not (t & FITS[kind]):
            wrong.append({"case_id": case_id, "kind": kind, "title": title, "truth": sorted(t)})
        elif truth_on.get(case_id) and target not in truth_on[case_id]:
            wrong_platform += 1
            wrong.append({"case_id": case_id, "kind": kind, "title": title, "truth": sorted(t),
                          "why": f"acted on {target}, injected on"
                                 f" {', '.join(sorted(truth_on[case_id]))}"})  # fmt: skip
    return {
        "lost_units": int(lost[0]),
        "lost_revenue": round(lost[1]),
        "ad_spend_while_out": round(waste),
        "median_hours_to_recover": round(sorted(times)[len(times) // 2], 1) if times else None,
        "wrong_actions": len(wrong),
        "wrong_platform_actions": wrong_platform,
        "wrong_action_list": wrong,
        "actions_on_noise_cases": noise_actions,
        "actions_by_kind": by_kind,
    }


def _rate(xs: list[bool | None]) -> float | None:
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 3) if xs else None


def summarize(runs: list[dict]) -> dict:
    cases = [c for r in runs for c in r["cases"]]
    real = [c for c in cases if c["truth"] and "primary" in c]
    noise = [c for c in cases if not c["truth"]]
    injected = sum(len(r["injections"]) for r in runs)
    missed = sum(len(r["missed_injections"]) for r in runs)
    hours = [c["hours_to_cause"] for c in real if c.get("hours_to_cause") is not None]

    by_cause: dict[str, dict] = {}
    for cause in sorted({t for c in real for t in c["truth"]}):
        cs = [c for c in real if cause in c["truth"]]
        by_cause[cause] = {
            "cases": len(cs),
            "primary_accuracy": _rate([c["primary"] in c["truth"] for c in cs]),
            "found": _rate([cause in c["predicted"] for c in cs]),
            "variant_accuracy": _rate([c["variant_correct"] for c in cs if c["primary"] == cause]),
        }
    return {
        "scenarios": len(runs),
        "injections": injected,
        "detected_injections": injected - missed,
        "cases": len(cases),
        "scored_cases": len(real),
        "noise_cases": len(noise),
        "cause_accuracy": _rate([c["primary_correct"] for c in real]),
        "first_finding_accuracy": _rate([c["first_correct"] for c in real]),
        "all_causes_accuracy": _rate([c["all_correct"] for c in real]),
        "variant_accuracy": _rate([c["variant_correct"] for c in real]),
        "responsible_accuracy": _rate([c["responsible_correct"] for c in real]),
        # cases with a platform to blame: did the finding name the right platform?
        "responsible_platform_accuracy": _rate([c.get("platform_correct") for c in real]),
        "wrong_blame": sum(1 for c in real if c["wrong_blame"]),
        "median_hours_to_cause": sorted(hours)[len(hours) // 2] if hours else None,
        "llm_tokens": sum(c.get("tokens", 0) for c in cases),
        "by_cause": by_cause,
        "by_platform": {
            plat: {
                "cases": len(cs),
                "cause_accuracy": _rate([c["primary_correct"] for c in cs]),
                "responsible_accuracy": _rate([c["responsible_correct"] for c in cs]),
            }
            for plat in sorted({c.get("platform", "swiftcart") for c in real})
            if (cs := [c for c in real if c.get("platform", "swiftcart") == plat])
        },
    }
