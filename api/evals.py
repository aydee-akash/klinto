"""Eval results for the UI, read from the files the eval harness saved (evals/results/)."""

from __future__ import annotations

import json
from pathlib import Path

RESULTS = Path(__file__).resolve().parent.parent / "evals" / "results"


def eval_summaries() -> list[dict]:
    out = []
    for path in sorted(RESULTS.glob("latest-*.json")):
        r = json.loads(path.read_text())
        out.append(
            {
                "file": path.name,
                "set": r["set"],
                "methods": r.get("methods_used", []),
                "model": r.get("model"),
                "finished_at": r["finished_at"],
                "policies": r.get("policies", ["klinto"]),
                "approval_delay_hours": r.get("approval_delay_hours"),
                "alert_only_delay_hours": r.get("alert_only_delay_hours"),
                "summary": r.get("summary"),
                "outcomes": r.get("outcomes"),
                "comparison": r.get("comparison"),
                "lost_revenue_by_cause": r.get("lost_revenue_by_cause"),
            }
        )
    out.sort(key=lambda x: x["finished_at"], reverse=True)
    return out
