"""Resend: a real copy of every email the agent sends after approval, to a demo inbox.

The people Klinto writes to are simulated (sim/counterparts.py) and keep getting every email
exactly as before; their replies still drive the simulation. When RESEND_API_KEY, RESEND_FROM and
RESEND_TO are all set, the runner (the live API run, `python -m agent watch`) also hands Tools an
EmailRelay, and each approved platform or logistics email is sent through Resend to RESEND_TO,
with "[Klinto case N]" in the subject so a reply can be matched back to its case
(POST /api/inbound/resend). RESEND_REPLY_TO, if set, becomes the reply-to address.

A Resend failure never stops a run: send() returns the error, which Tools writes to the audit log.
Eval runs and tests build Tools without a relay, so they never send real email.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass

log = logging.getLogger("klinto.email")

TAG_RE = re.compile(r"\[Klinto case (\d+)\]", re.IGNORECASE)
TIMEOUT_S = 10
ROLE = {
    "platform_am": "the platform account manager (Priya, SwiftCart)",
    "logistics": "the logistics partner (Ravi, FleetLine)",
}
ROLE_BY_PLATFORM = {
    "minuto": {
        "platform_am": "the platform account manager (Arjun, Minuto)",
        "support": "Minuto Brand Care",
    },
}


def case_tag(case_id: int) -> str:
    return f"[Klinto case {case_id}]"


def tagged_subject(case_id: int, subject: str) -> str:
    return subject if case_tag(case_id) in subject else f"{case_tag(case_id)} {subject}"


def case_from_subject(subject: str | None) -> int | None:
    m = TAG_RE.search(subject or "")
    return int(m.group(1)) if m else None


def _split(value: str) -> list[str]:
    return [a.strip() for a in value.split(",") if a.strip()]


@dataclass(frozen=True)
class EmailRelay:
    api_key: str
    sender: str
    to: tuple[str, ...]
    reply_to: str | None = None

    def __repr__(self) -> str:  # never show the key
        return f"EmailRelay(sender={self.sender!r}, to={self.to!r}, reply_to={self.reply_to!r})"

    @classmethod
    def from_env(cls) -> EmailRelay | None:
        key = os.environ.get("RESEND_API_KEY", "").strip()
        sender = os.environ.get("RESEND_FROM", "").strip()
        to = tuple(_split(os.environ.get("RESEND_TO", "")))
        if not (key and sender and to):
            return None
        return cls(key, sender, to, os.environ.get("RESEND_REPLY_TO", "").strip() or None)

    def send(
        self, case_id: int, counterpart: str, subject: str, body: str, platform: str | None = None
    ) -> dict:
        """Send one email. Returns {"provider", "to", "subject", "id"} or {..., "error"}; never
        raises. platform: whose account manager it went to (SwiftCart's when None)."""
        subj = tagged_subject(case_id, subject)
        role = ROLE_BY_PLATFORM.get(platform or "", {}).get(counterpart) or ROLE.get(
            counterpart, counterpart
        )
        note = (
            f"Klinto demo copy. In the simulation this email went to "
            f"{role}. Reply to it and the reply is filed on "
            f"case {case_id}.\n\n"
        )
        params: dict = {
            "from": self.sender,
            "to": list(self.to),
            "subject": subj,
            "text": note + body,
            "tags": [{"name": "case_id", "value": str(case_id)}],
        }
        if self.reply_to:
            params["reply_to"] = self.reply_to
        out = {"provider": "resend", "to": list(self.to), "subject": subj}
        try:
            import resend

            resend.api_key = self.api_key
            if not isinstance(resend.default_http_client, resend.RequestsClient) or (
                getattr(resend.default_http_client, "_timeout", None) != TIMEOUT_S
            ):
                resend.default_http_client = resend.RequestsClient(timeout=TIMEOUT_S)
            resp = resend.Emails.send(params)
            out["id"] = resp["id"] if isinstance(resp, dict) else getattr(resp, "id", None)
        except Exception as e:
            msg = f"{type(e).__name__}: {e}".replace(self.api_key, "***")[:300]
            log.warning("Resend: could not send the case %s email (%s)", case_id, type(e).__name__)
            out["error"] = msg
        return out
