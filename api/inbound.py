"""Real email replies, received through Resend's inbound-email webhook (POST /api/inbound/resend).

On when RESEND_WEBHOOK_SECRET or RESEND_API_KEY is set (otherwise the endpoint answers 404).
With RESEND_WEBHOOK_SECRET the Svix-style signature (svix-id, svix-timestamp, svix-signature) is
checked with the resend package's own verifier, which also rejects stale timestamps; without it
the payload is accepted unverified and a warning is logged.

A reply is matched to its case by the "[Klinto case N]" tag the relay put in the subject, and
stored as an inbound message (direction 'in', source 'email') at the run's current simulated
time. It is shown with the case but never drives the simulation: the simulated counterparts
still decide what happens.
"""

from __future__ import annotations

import json
import logging
import os

import psycopg
from psycopg.types.json import Jsonb

from agent.email_relay import case_from_subject

log = logging.getLogger("klinto.email")

MAX_BODY = 20_000


class InboundError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def enabled() -> bool:
    return bool(os.environ.get("RESEND_WEBHOOK_SECRET") or os.environ.get("RESEND_API_KEY"))


def verify(raw: bytes, headers) -> dict:
    """Check the signature (when a secret is set) and return the parsed event."""
    try:
        payload = raw.decode("utf-8")
    except UnicodeDecodeError as e:
        raise InboundError(400, "body is not UTF-8") from e
    secret = os.environ.get("RESEND_WEBHOOK_SECRET")
    if secret:
        import resend

        try:
            event = resend.Webhooks.verify(
                {
                    "payload": payload,
                    "headers": {
                        "id": headers.get("svix-id") or "",
                        "timestamp": headers.get("svix-timestamp") or "",
                        "signature": headers.get("svix-signature") or "",
                    },
                    "webhook_secret": secret,
                }
            )
        except ValueError as e:
            log.warning("Resend webhook: signature check failed")
            raise InboundError(401, "invalid webhook signature") from e
        return dict(event)
    log.warning("Resend webhook: RESEND_WEBHOOK_SECRET is not set; accepting unverified")
    try:
        event = json.loads(payload)
    except json.JSONDecodeError as e:
        raise InboundError(400, "body is not JSON") from e
    if not isinstance(event, dict):
        raise InboundError(400, "body is not a JSON object")
    return event


def fetch_body(email_id: str | None) -> str | None:
    """Resend's webhook carries no body; fetch it with the API key. None on any failure."""
    key = os.environ.get("RESEND_API_KEY")
    if not (key and email_id):
        return None
    try:
        import resend

        resend.api_key = key
        email = resend.Emails.Receiving.get(email_id)
        return (email.get("text") or "").strip() or None
    except Exception as e:
        log.warning("Resend: could not fetch the received email (%s)", type(e).__name__)
        return None


def store_reply(conn: psycopg.Connection, event: dict, fetch=fetch_body) -> dict:
    """File an email.received event on its case. Returns what happened (never raises for content
    problems, so Resend does not retry an email we cannot use)."""
    kind = event.get("type")
    if kind != "email.received":
        return {"stored": False, "reason": f"ignored event {kind!r}"}
    data = event.get("data") or {}
    subject = str(data.get("subject") or "")
    case_id = case_from_subject(subject)
    if case_id is None:
        return {"stored": False, "reason": "no [Klinto case N] tag in the subject"}
    row = conn.execute(
        "select c.run_id, r.sim_now from cases c join sim_runs r on r.id = c.run_id"
        " where c.id = %s",
        (case_id,),
    ).fetchone()
    if row is None:
        return {"stored": False, "reason": f"no case {case_id}", "case_id": case_id}
    run_id, now = row
    email_id = data.get("email_id")
    if email_id:
        dup = conn.execute(
            "select id from messages where direction = 'in' and external_id = %s", (email_id,)
        ).fetchone()
        if dup:
            return {"stored": False, "reason": "already stored", "message_id": dup[0]}
    # The reply answers the latest email on the case; prefer one that went out for real.
    last = conn.execute(
        "select counterpart, action_id, platform from messages"
        " where case_id = %s and direction = 'out'"
        " order by (external_id is not null) desc, sim_ts desc, id desc limit 1",
        (case_id,),
    ).fetchone()
    counterpart, action_id, platform = last if last else ("platform_am", None, None)
    body = data.get("text") or fetch(email_id) or "(The reply's text could not be fetched.)"
    sender = data.get("from")
    msg_id = conn.execute(
        "insert into messages (run_id, case_id, action_id, sim_ts, direction, counterpart,"
        " subject, body, source, external_id, sender, platform)"
        " values (%s,%s,%s,%s,'in',%s,%s,%s,'email',%s,%s,%s)"
        " on conflict (external_id) where direction = 'in' and external_id is not null"
        " do nothing returning id",
        (run_id, case_id, action_id, now, counterpart, subject[:500], str(body)[:MAX_BODY],
         email_id, str(sender)[:320] if sender else None, platform),
    ).fetchone()  # fmt: skip
    if msg_id is None:
        return {"stored": False, "reason": "already stored"}
    conn.execute(
        "insert into audit_log (run_id, sim_ts, actor, action, case_id, details)"
        " values (%s,%s,%s,%s,%s,%s)",
        (
            run_id,
            now,
            "resend-webhook",
            "email_reply_received",
            case_id,
            Jsonb({"message_id": msg_id[0], "resend_email_id": email_id}),
        ),
    )
    return {"stored": True, "case_id": case_id, "message_id": msg_id[0]}
