"""Communicator agent: writes the emails and tickets the Resolver's plan calls for, and sends them.

Drafts are written when an action is proposed, so the human sees exactly what will go out before
approving. Every draft carries its evidence rows as an attachment list (table, row id, claim).

The text comes from Claude Haiku 5.5 when a key is set and method allows it; otherwise from a
template filled with the same facts. The request itself (what is asked, for which stores) is
structured data that code fills in, never the model.

When the Investigator found that a reorder-level problem repeats an earlier case (agent/learn.py),
the platform email cites that case and asks for a lasting change, not another one-off fix.

Platforms: each email or ticket goes to the case's platform (its account manager by name, its
support desk), read from the run's `platforms` rows; SwiftCart's text is what it always was.
A follow-up (after a "needs more" reply) says it is sending the data asked for.
"""

from __future__ import annotations

import os
from datetime import datetime

from pydantic import BaseModel

from agent import tracing
from sim.config import TZ

MODEL = "claude-haiku-5-5"
SIGN_OFF = "Tara Foods supply team"

SYSTEM = """You write short, specific operational emails for Tara Foods, a consumer brand that \
sells on the SwiftCart quick commerce platform. You get the facts and the request. Write one \
email: a clear subject, then a body of at most 140 words: what went wrong (with the store names \
and numbers you were given), what you ask for, by when. Mention that the data rows are attached. \
Plain text, no markdown, no invented facts, sign off as "Tara Foods supply team"."""


class Draft(BaseModel):
    subject: str
    body: str


def _bullets(evidence: list[dict], n: int = 6) -> str:
    # An earlier case's finding (a repeat) is cited in the request itself, not as a data row.
    rows = [e for e in evidence if e.get("table") != "findings"]
    return "\n".join(f"- {e['claim']}" for e in rows[:n])


def template(kind: str, request: str, ctx: dict, follow_up: bool = False) -> Draft:
    sku, stores, ev = ctx["sku_name"], ctx["store_names"], ctx["evidence"]
    platform = ctx.get("platform_name") or "SwiftCart"
    am = (ctx.get("am_name") or "Priya").split()[0]
    support = ctx.get("support_name") or f"{platform} Seller Support"
    where = f"{len(stores)} Bengaluru stores" if len(stores) != 1 else stores[0]
    if ctx.get("multi_platform") and len(stores) != 1:
        where = f"{len(stores)} {platform} Bengaluru stores"
    if request == "raise_reorder_levels":
        subject = f"Reorder levels too low for {sku} in {where}"
        ask = (
            "Your mother hub has stock, but the reorder levels in these stores are too low for "
            "their demand, so they run dry between refills:"
        )
        req = (
            "Could you restore the standard reorder levels for these stores before the next cycle?"
        )
        hello = f"Hi {am},"
        rep = ctx.get("repeat_of")
        if rep and rep.get("variant") == "low_reorder":
            # Learned: the same stores' levels were too low on this product within the week.
            when = datetime.fromisoformat(rep["opened_at"]).astimezone(TZ)
            subject = f"Again: reorder levels too low for {sku} in {where}"
            req = (
                f"This has happened before: our case {rep['case_id']}, opened {when:%a %d %b},"
                " was the same reorder-level problem on this product. Could you restore the"
                " standard levels before the next cycle and make the change lasting, so these"
                " stores do not drop back to a level below their demand?"
            )
    elif request == "resume_dispatch":
        subject = f"Refills not dispatched: {sku} in {where}"
        ask = "These stores asked for refills that were never sent, while the hub had stock:"
        req = "Could you check the dispatch for these stores and send a run today?"
        hello = f"Hi {am},"
    elif request == "extra_refill":
        subject = f"Extra refill run needed: {sku}"
        ask = "Demand is running far above forecast and stores are emptying before the next cycle:"
        req = "Could you send an extra hub-to-store run for this product now?"
        hello = f"Hi {am},"
    elif request == "fix_slots":
        subject = f"Missed delivery slots for {sku}: {', '.join(ctx.get('po_numbers', [])[:3])}"
        ask = f"Our trucks for this product reached the {platform} hub after the slot closed:"
        req = "Could you move these trucks to an earlier departure so they make the next slots?"
        hello = "Hi Ravi,"
    elif kind == "raise_ticket" and request == "phantom":
        subject = f"Phantom stock: {sku} shows in stock but orders cancel ({where})"
        ask = "The app shows stock in these stores, but orders for it are being cancelled:"
        req = "Please run a shelf count and correct the stock in these stores."
        hello = f"Hello {support},"
    else:  # listing ticket
        subject = f"Listing problem: {sku} not orderable in {where}"
        ask = "The product is not orderable in these stores:"
        req = "Please restore the listing in these stores."
        hello = f"Hello {support},"
    if follow_up:  # after a "needs more" reply: the same ask, with the sales rows added
        subject = f"More data: {subject}"
        ask = "As you asked, here is the store-level data again, now with recent sales:\n\n" + ask
        n = len(ev) + 2  # every row, the new sales rows included
    else:
        n = 6
    body = (
        f"{hello}\n\n{ask}\n\n{_bullets(ev, n)}\n\n{req} The data rows are attached."
        f"\n\nThanks,\n{SIGN_OFF}"
    )
    return Draft(subject=subject, body=body)


def draft(
    kind: str, request: str, ctx: dict, method: str = "auto", follow_up: bool = False
) -> tuple[Draft, str | None]:
    """Returns the draft and the model that wrote it (None for the template)."""
    base = template(kind, request, ctx, follow_up)
    use_llm = method == "llm" or (method == "auto" and os.environ.get("ANTHROPIC_API_KEY"))
    if not use_llm:
        return base, None
    try:
        import anthropic

        platform_name = ctx.get("platform_name") or "SwiftCart"
        note = ""
        if platform_name != "SwiftCart":  # the system prompt names SwiftCart; say who this is
            note = f"(This email goes to {platform_name}, another platform, not SwiftCart.)\n"
        facts = (
            f"To: {'logistics partner' if request == 'fix_slots' else platform_name}\n{note}"
            f"Product: {ctx['sku_name']}\nStores: {', '.join(ctx['store_names'])}\n"
            f"Request: {base.subject}\nFacts:\n{_bullets(ctx['evidence'])}\n"
            f"Template to improve on:\n{base.body}"
        )
        with tracing.observation(
            "communicator.draft",
            as_type="generation",
            model=MODEL,
            model_parameters={"max_tokens": 1200},
            run_id=ctx.get("run_id"),
            case_id=ctx.get("case_id"),
            metadata={"kind": kind, "request": request},
            input=facts,
        ) as gen:
            resp = anthropic.Anthropic().messages.parse(
                model=MODEL,
                max_tokens=1200,
                system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": facts}],
                output_format=Draft,
            )
            gen.llm_response(resp)
            if resp.stop_reason == "refusal" or resp.parsed_output is None:
                gen.warn(f"no draft (stop_reason={resp.stop_reason}); used the template")
                return base, None
            if gen.active:
                gen.update(output=resp.parsed_output.model_dump())
        return resp.parsed_output, MODEL
    except Exception:
        return base, None
