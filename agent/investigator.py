"""Investigator agent: works out why a case happened, who is responsible, and with what evidence.

Two methods over the same signals (agent/signals.py):

- rules: a fixed decision list. Always available, free, and the baseline the LLM must beat.
- llm:   Claude Sonnet 5.5 reads the signals and the candidate evidence rows and returns the
         cause(s) with structured output. Code then checks every evidence id it cites against
         the candidates and the database; a cause left with no valid evidence is dropped. Any
         failure (no key, refusal, API error, nothing valid) falls back to the rules.

Reads only public tables, never `truth`. Writes findings, evidence and the audit log.

A case is one SKU on one platform. When a finding holds the platform responsible ('platform' or
'shared'), it names which one (findings.responsible_platform), and with more than one platform in
the run the summary says so ("Responsible: the platform (Minuto)").
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal

import psycopg
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from agent import tracing
from agent.learn import Repeat, find_repeats
from agent.signals import CaseFacts, Evidence, check_evidence, gather

ACTOR = "investigator"
MODEL = "claude-sonnet-5-5"
REPORT_AT = 0.5  # causes at or above this confidence are reported (stacked causes)
SPIKE_STRONG_Z = 10.0  # an eventless spike this far above forecast counts beside another cause
REINVESTIGATE_AFTER_HOURS = 6
MAX_INVESTIGATIONS = 3

CAUSES = (
    "short_shipment",
    "po_problem",
    "platform_not_moving",
    "demand_spike",
    "listing_problem",
    "warehouse_rejection",
)
VARIANTS: dict[str, tuple[str | None, ...]] = {
    "short_shipment": (None,),
    "po_problem": ("unfilled", "missed_slot"),
    "platform_not_moving": ("low_reorder", "dispatch_stalled"),
    "demand_spike": (None,),
    "listing_problem": ("delisted", "not_serviceable", "phantom"),
    "warehouse_rejection": ("short_shelf_life", "damaged", "qc_failed"),
}
RESPONSIBLE = {
    "short_shipment": "brand",
    "po_problem": "brand",
    "platform_not_moving": "platform",
    "demand_spike": "none",
    "listing_problem": "platform",
    "warehouse_rejection": "brand",
}
LABEL = {
    "short_shipment": "Brand shipped too little",
    "po_problem": "Purchase order problem",
    "platform_not_moving": "Platform not moving stock",
    "demand_spike": "Demand spike",
    "listing_problem": "Listing problem",
    "warehouse_rejection": "Rejected at the warehouse",
    "unknown": "Cause not found",
}
VARIANT_LABEL = {
    "unfilled": "PO never confirmed",
    "missed_slot": "delivery slot missed",
    "low_reorder": "reorder level too low",
    "dispatch_stalled": "refills not dispatched",
    "delisted": "delisted",
    "not_serviceable": "not serviceable",
    "phantom": "phantom stock",
    "short_shelf_life": "short shelf life",
    "damaged": "damaged packaging",
    "qc_failed": "failed quality check",
}


@dataclass
class CauseCall:
    cause: str
    variant: str | None
    confidence: float
    evidence: list[Evidence] = field(default_factory=list)
    explanation: str = ""


@dataclass
class Finding:
    method: Literal["rules", "llm"]
    model: str | None
    causes: list[CauseCall]
    summary: str
    usage: dict | None = None
    note: str | None = None  # why the LLM path was not used, if it was not

    @property
    def primary(self) -> CauseCall | None:
        return self.causes[0] if self.causes else None

    @property
    def responsible(self) -> str:
        return responsible_for([c.cause for c in self.causes])


def responsible_for(causes: list[str]) -> str:
    who = {RESPONSIBLE[c] for c in causes if c in RESPONSIBLE} - {"none"}
    if not who:
        return "none"
    return who.pop() if len(who) == 1 else "shared"


def describe(cause: str, variant: str | None) -> str:
    label = LABEL.get(cause, cause)
    return f"{label}: {VARIANT_LABEL[variant]}" if variant in VARIANT_LABEL else label


# ------------------------------------------------------------------ rules


def classify_rules(facts: CaseFacts) -> Finding:
    s = facts.signals
    hub = s["hub_low"]
    hub_short = hub.present or s["short_transfers"].present
    upstream_ev = (hub.evidence[:1] if hub.present else []) + s["short_transfers"].evidence[:2]
    calls: dict[str, CauseCall] = {}

    def add(cause, variant, conf, evidence):
        if cause not in calls or calls[cause].confidence < conf:
            calls[cause] = CauseCall(cause, variant, round(conf, 2), list(evidence))

    if s["listing_off"].present:
        statuses = [e.claim for e in s["listing_off"].evidence]
        variant = "delisted" if any("delisted" in c for c in statuses) else "not_serviceable"
        add("listing_problem", variant, 0.9, s["listing_off"].evidence)
    if s["phantom_stock"].present:
        add("listing_problem", "phantom", 0.85, s["phantom_stock"].evidence)
    if s["stalled_dispatch"].present:
        add("platform_not_moving", "dispatch_stalled", 0.9, s["stalled_dispatch"].evidence)
    if s["reorder_low"].present:
        add("platform_not_moving", "low_reorder", 0.85, s["reorder_low"].evidence)

    # Upstream causes empty the platform's mother hub; they explain a case best when it is empty.
    up = 0.85 if hub_short else 0.55
    if s["qc_rejected"].present:
        claims = " ".join(e.claim for e in s["qc_rejected"].evidence)
        variant = next(
            (
                v
                for v in ("short_shelf_life", "damaged", "qc_failed")
                if v.replace("_", " ") in claims
            ),
            "qc_failed",
        )
        add("warehouse_rejection", variant, up, s["qc_rejected"].evidence + upstream_ev)
    if s["po_unconfirmed"].present:
        add("po_problem", "unfilled", up, s["po_unconfirmed"].evidence + upstream_ev)
    if s["slot_missed"].present:
        add("po_problem", "missed_slot", up, s["slot_missed"].evidence + upstream_ev)
    if s["short_shipment"].present:
        add("short_shipment", None, up, s["short_shipment"].evidence + upstream_ev)

    d = s["demand_above_forecast"]
    has_event = any(e.table == "external_events" for e in d.evidence)
    # A spike with no public event behind it, next to a cause that already explains the case,
    # is usually noise at low volume (a 10-store platform swings widely hour to hour): keep it
    # as a note below REPORT_AT unless it is far outside the noise. Injected and real-world
    # spikes with an event (a match, a festival) are unaffected.
    explained = any(c.confidence >= 0.85 for c in calls.values())
    if d.present and not has_event and explained and (d.strength or 0) < SPIKE_STRONG_Z:
        add("demand_spike", None, 0.45, d.evidence)
    elif d.present:
        add("demand_spike", None, 0.9 if has_event else 0.8, d.evidence)
    elif d.value is not None and d.value >= 1.4 and has_event:
        add("demand_spike", None, 0.6, d.evidence)

    ranked = sorted(calls.values(), key=lambda c: -c.confidence)
    reported = [c for c in ranked if c.confidence >= REPORT_AT] or ranked[:1]
    if not reported:
        reported = [CauseCall("unknown", None, 0.2, s["hub_low"].evidence[-1:])]
    return Finding("rules", None, reported, _summary(facts, reported))


def responsible_platform(responsible: str, platform: str) -> str | None:
    """The platform held responsible: the case's own, when the platform is (partly) at fault."""
    return platform if responsible in ("platform", "shared") else None


def _summary(facts: CaseFacts, causes: list[CauseCall]) -> str:
    parts = [f"{describe(c.cause, c.variant)} ({c.confidence:.0%})" for c in causes]
    who = responsible_for([c.cause for c in causes])
    whom = {
        "brand": "the brand",
        "platform": "the platform",
        "shared": "both",
        "none": "nobody",
    }[who]
    noun = "store" if len(facts.store_ids) == 1 else "stores"
    where = f"{facts.city} {noun}"
    if facts.platforms_in_run > 1:  # name the platform (SwiftCart-only runs read as before)
        where = f"{facts.platform_name} {facts.city} {noun}"
        whom = {"platform": f"the platform ({facts.platform_name})",
                "shared": f"both (the brand and {facts.platform_name})"}.get(who, whom)  # fmt: skip
    return (
        f"{facts.sku_name} in {len(facts.store_ids)} {where}: "
        + " plus ".join(parts)
        + f". Responsible: {whom}."
    )


# ------------------------------------------------------------------ LLM

SYSTEM = """You investigate stockouts for a consumer brand that sells on a quick commerce \
platform (dark stores refilled from the platform's mother hub, which the brand supplies against \
purchase orders). For one case, one product out or running out in several dark stores, you get \
signals computed from the platform's and brand's data, and a list of evidence rows, each with \
an id like E3 and a claim read from one database row.

Decide which of these six causes explain the case. Report every cause that genuinely contributed \
(two can stack), most important first.

- short_shipment: the brand shipped too little. The mother hub is low too, and recent shipments \
  came in below the PO quantity, or dispatches failed for lack of stock at the brand DC.
- po_problem: a purchase order went wrong. variant "unfilled" when POs were never confirmed by \
  the brand or expired; variant "missed_slot" when trucks missed the warehouse delivery slot.
- platform_not_moving: the platform has stock but is not moving it to stores. variant \
  "low_reorder" when the stores' reorder levels are too low for their demand or were cut; \
  variant "dispatch_stalled" when refills were not dispatched although the hub had stock.
- demand_spike: sales ran far above forecast (an event, an ad push, weather). Nobody's fault.
- listing_problem: variant "delisted" or "not_serviceable" when the listing status is off in \
  those stores; variant "phantom" when the app shows stock but orders get cancelled.
- warehouse_rejection: shipments were rejected at the platform warehouse. variant from the \
  reason: "short_shelf_life", "damaged" or "qc_failed".

How to weigh the signals:
- A cause upstream of the mother hub (short_shipment, po_problem, warehouse_rejection) explains \
  the case when the hub ran low or store refills were cut short. If the hub was fine, upstream \
  trouble is at most a minor factor.
- Small transit damage (a few percent rejected) is normal and is not a cause.
- If the hub was full and stores still ran dry, look at the platform (reorder levels, stalled \
  dispatches) or the listing before anything upstream.
- A demand spike needs sales clearly above forecast; a public event at the time makes it firmer.

Rules for the answer:
- Cite only evidence ids from the list, and only ones that support that cause. A cause with no \
  supporting evidence id must not be reported.
- confidence is your probability (0 to 1) that the cause contributed.
- explanation: one or two plain sentences on why, for the brand's operations team.
- summary: two sentences at most: what happened and who should act."""


class LlmCause(BaseModel):
    cause: Literal[
        "short_shipment",
        "po_problem",
        "platform_not_moving",
        "demand_spike",
        "listing_problem",
        "warehouse_rejection",
    ]
    variant: str | None
    confidence: float
    evidence_ids: list[str]
    explanation: str


class LlmFinding(BaseModel):
    causes: list[LlmCause]
    summary: str


def _prompt(facts: CaseFacts) -> tuple[str, dict[str, Evidence]]:
    ids: dict[str, Evidence] = {}
    for e in facts.evidence_rows():
        key = (e.table, e.row_id)
        if any((x.table, x.row_id) == key for x in ids.values()):
            continue
        ids[f"E{len(ids) + 1}"] = e
    signals = [
        {"signal": s.name, "present": s.present, "detail": s.detail, "value": s.value}
        for s in facts.signals.values()
    ]
    body = {
        "case": {
            "product": f"{facts.sku_name} ({facts.sku_code})",
            "city": facts.city,
            **(
                {"platform": f"{facts.platform_name} (its mother hub {facts.hub_code})"}
                if facts.platforms_in_run > 1
                else {}
            ),
            "opened_at": f"{facts.opened_at:%a %d %b %H:%M}",
            "now": f"{facts.now:%a %d %b %H:%M}",
            "stores_affected": [facts.store_names[s] for s in facts.store_ids],
            "alerts_by_kind": facts.alert_kinds,
        },
        "signals": signals,
        "evidence": {k: f"[{e.table}] {e.claim}" for k, e in ids.items()},
    }
    return json.dumps(body, indent=1, default=str), ids


def classify_llm(conn: psycopg.Connection, facts: CaseFacts, client=None) -> Finding:
    """Ask Claude. Raises on any failure; the caller falls back to the rules."""
    import anthropic

    client = client or anthropic.Anthropic()
    text, ids = _prompt(facts)
    with tracing.observation(
        "investigator.classify",
        as_type="generation",
        model=MODEL,
        model_parameters={"max_tokens": 4000, "effort": "medium"},
        run_id=facts.run_id,
        case_id=facts.case_id,
        input=text,
    ) as gen:
        resp = client.beta.messages.parse(
            model=MODEL,
            max_tokens=4000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            thinking={"type": "adaptive"},
            output_config={"effort": "medium"},
            system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": text}],
            output_format=LlmFinding,
        )
        gen.llm_response(resp)
        if resp.stop_reason == "refusal":
            raise RuntimeError("model declined")
        out: LlmFinding | None = resp.parsed_output
        if out is None:
            raise RuntimeError(f"no parsed output (stop_reason={resp.stop_reason})")
        if gen.active:
            gen.update(output=out.model_dump(mode="json"))

    calls: list[CauseCall] = []
    for c in out.causes:
        variant = c.variant if c.variant in VARIANTS[c.cause] else VARIANTS[c.cause][0]
        cited = [ids[i] for i in dict.fromkeys(c.evidence_ids) if i in ids]
        valid = check_evidence(conn, facts.run_id, cited)
        if not valid or any(x.cause == c.cause for x in calls):
            continue
        conf = min(1.0, max(0.0, float(c.confidence)))
        calls.append(CauseCall(c.cause, variant, round(conf, 2), valid, c.explanation))
    calls.sort(key=lambda c: -c.confidence)
    reported = [c for c in calls if c.confidence >= REPORT_AT] or calls[:1]
    if not reported:
        raise RuntimeError("no cause with valid evidence")
    u = resp.usage
    usage = {
        "input_tokens": u.input_tokens,
        "output_tokens": u.output_tokens,
        "cache_read_input_tokens": getattr(u, "cache_read_input_tokens", None),
        "cache_creation_input_tokens": getattr(u, "cache_creation_input_tokens", None),
        "served_by": resp.model,
    }
    return Finding("llm", MODEL, reported, out.summary.strip(), usage)


def llm_available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


# ------------------------------------------------------------------ agent


class Investigator:
    """Investigates new cases and re-investigates when the picture changes."""

    def __init__(self, conn: psycopg.Connection, run_id: int, method: str = "auto", client=None):
        if method not in ("auto", "rules", "llm"):
            raise ValueError("method must be auto, rules or llm")
        self.conn, self.run_id, self.client = conn, run_id, client
        self.use_llm = method == "llm" or (method == "auto" and llm_available())

    def due(self, now: datetime) -> list[int]:
        """Cases to (re)investigate now:

        - an active case with no finding yet;
        - a case the Monitor reopened since its last finding;
        - an active case with new out-of-stock alerts, at least REINVESTIGATE_AFTER_HOURS after
          the last finding (at most MAX_INVESTIGATIONS times).
        """
        rows = self.conn.execute(
            """
            select c.id, c.status, f.last_ts, coalesce(f.n, 0)
            from cases c
            left join lateral (
              select max(sim_ts) as last_ts, count(*) as n from findings where case_id = c.id
            ) f on true
            where c.run_id = %s
              and c.status in ('open', 'investigating', 'awaiting_approval', 'resolving')
            order by c.id
            """,
            (self.run_id,),
        ).fetchall()
        out = []
        for case_id, status, last_ts, n in rows:
            if n == 0 or (status == "open" and n < 2 * MAX_INVESTIGATIONS):
                out.append(case_id)
            elif n < MAX_INVESTIGATIONS and now - last_ts >= timedelta(
                hours=REINVESTIGATE_AFTER_HOURS
            ):
                fresh = self.conn.execute(
                    "select 1 from alerts where case_id = %s and ts > %s"
                    " and kind in ('unavailable', 'orders_cancelled') limit 1",
                    (case_id, last_ts),
                ).fetchone()
                if fresh:
                    out.append(case_id)
        return out

    def tick(self, now: datetime) -> list[int]:
        """Investigate whatever is due. Returns the new finding ids."""
        return [self.investigate(case_id, now) for case_id in self.due(now)]

    def investigate(self, case_id: int, now: datetime) -> int:
        self._log(
            now, "investigation_started", case_id, {"method": "llm" if self.use_llm else "rules"}
        )
        self.conn.execute(
            "update cases set status = 'investigating', updated_at = %s"
            " where id = %s and status = 'open'",
            (now, case_id),
        )
        facts = gather(self.conn, case_id, now)
        finding = None
        if self.use_llm:
            try:
                finding = classify_llm(self.conn, facts, self.client)
            except Exception as exc:  # any failure: the rules still give an answer
                finding = classify_rules(facts)
                finding.note = f"LLM unavailable, used rules: {type(exc).__name__}: {exc}"[:300]
        if finding is None:
            finding = classify_rules(facts)
        # Learning fed back: an earlier case of this product with the same cause, within a week.
        repeats = find_repeats(self.conn, self.run_id, case_id, [c.cause for c in finding.causes])
        if repeats:
            finding.summary += " Repeat of " + ", ".join(r.note for r in repeats) + "."
        finding_id = self._store(case_id, now, facts, finding, repeats)
        p = finding.primary
        blamed = responsible_platform(finding.responsible, facts.platform)
        self._log(
            now,
            "cause_found",
            case_id,
            {
                "finding_id": finding_id,
                "method": finding.method,
                "cause": p.cause,
                "variant": p.variant,
                "label": describe(p.cause, p.variant),
                "confidence": p.confidence,
                "responsible": finding.responsible,
                **({"responsible_platform": blamed} if facts.platforms_in_run > 1 else {}),
                "also": [c.cause for c in finding.causes[1:]],
                **({"repeat_of": {r.cause: r.case_id for r in repeats}} if repeats else {}),
                **({"note": finding.note} if finding.note else {}),
            },
        )
        return finding_id

    def _store(
        self,
        case_id: int,
        now: datetime,
        facts: CaseFacts,
        f: Finding,
        repeats: list[Repeat] | None = None,
    ) -> int:
        p = f.primary
        signals = {
            k: {"present": s.present, "detail": s.detail, "value": s.value}
            for k, s in facts.signals.items()
        }
        if repeats:
            signals["repeat"] = {
                "present": True,
                "detail": "Same cause as " + ", ".join(r.note for r in repeats),
                "value": repeats[0].case_id,
                "of": [r.to_dict() for r in repeats],
            }
        causes = [
            {
                "cause": c.cause,
                "variant": c.variant,
                "confidence": c.confidence,
                "label": describe(c.cause, c.variant),
                "explanation": c.explanation,
            }
            for c in f.causes
        ]
        finding_id = self.conn.execute(
            """
            insert into findings (run_id, case_id, sim_ts, method, model, primary_cause, variant,
              responsible, confidence, causes, summary, signals, usage, responsible_platform)
            values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id
            """,
            (
                self.run_id,
                case_id,
                now,
                f.method,
                f.model,
                p.cause,
                p.variant,
                f.responsible,
                p.confidence,
                Jsonb(causes),
                f.summary,
                Jsonb(signals),
                Jsonb(f.usage) if f.usage else None,
                responsible_platform(f.responsible, facts.platform),
            ),
        ).fetchone()[0]
        seen = set()
        rows = []
        for c in f.causes:
            for e in c.evidence:
                if (c.cause, e.table, e.row_id) in seen:
                    continue
                seen.add((c.cause, e.table, e.row_id))
                rows.append((finding_id, c.cause, e.table, e.row_id, e.claim))
        # A repeated cause cites the earlier case's finding row.
        rows += [(finding_id, r.cause, "findings", r.finding_id, r.claim) for r in repeats or []]
        if rows:
            with self.conn.cursor() as cur:
                cur.executemany(
                    "insert into evidence (finding_id, cause, source_table, source_row_id, claim)"
                    " values (%s,%s,%s,%s,%s)",
                    rows,
                )
        return finding_id

    def _log(self, now: datetime, action: str, case_id: int | None, details: dict) -> None:
        self.conn.execute(
            "insert into audit_log (run_id, sim_ts, actor, action, case_id, details)"
            " values (%s,%s,%s,%s,%s,%s)",
            (self.run_id, now, ACTOR, action, case_id, Jsonb(details)),
        )
