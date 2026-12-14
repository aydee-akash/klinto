"""Week-two integrations: Langfuse tracing, Resend email (send and receive), Clerk sign-in.

No test reaches the network: Langfuse, Resend, Anthropic and the Clerk JWKS are all faked.
"""

import base64
import hashlib
import hmac
import json
import logging
import os
import time
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

os.environ["KLINTO_API_TEST_DB"] = "1"  # the API must use the throwaway database in tests

from fastapi.testclient import TestClient  # noqa: E402

from agent import communicator, tracing  # noqa: E402
from agent.email_relay import EmailRelay, case_from_subject, tagged_subject  # noqa: E402
from agent.investigator import LlmCause, LlmFinding, classify_llm  # noqa: E402
from agent.monitor import Monitor  # noqa: E402
from agent.orchestrator import HourReport, Orchestrator  # noqa: E402
from agent.signals import gather  # noqa: E402
from agent.tools import Tools  # noqa: E402
from api import auth, inbound  # noqa: E402
from api.app import app  # noqa: E402
from sim.counterparts import Counterparts  # noqa: E402
from sim.scenario import Injection, Scenario  # noqa: E402
from sim.world import World  # noqa: E402

SCENARIOS = Path(__file__).parent.parent / "sim" / "scenarios"


def short(name: str, days: int, *injections: Injection) -> Scenario:
    return Scenario(name=name, seed=5, days=days, injections=list(injections))


def make_case(db) -> tuple[World, int]:
    world = World(short("t_integrations", 2), db)
    case_id = db.execute(
        "insert into cases (run_id, sku_id, city, opened_at, updated_at)"
        " select %s, id, 'Bengaluru', %s, %s from skus where run_id = %s limit 1 returning id",
        (world.run_id, world.ts(0), world.ts(0), world.run_id),
    ).fetchone()[0]
    return world, case_id


def propose_email(db, world: World, case_id: int) -> int:
    return db.execute(
        "insert into actions (run_id, case_id, sim_ts, agent, kind, tier, title, params)"
        " values (%s,%s,%s,'resolver','email_platform','needs_approval','Email the AM','{}')"
        " returning id",
        (world.run_id, case_id, world.ts(0)),
    ).fetchone()[0]


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


# ------------------------------------------------------------------ Langfuse


class FakeObservation:
    def __init__(self, kw):
        self.kw, self.updates, self.ended = kw, [], False

    def update(self, **kw):
        self.updates.append(kw)

    def merged(self) -> dict:
        out = {"metadata": dict(self.kw.get("metadata") or {})}
        for u in self.updates:
            for k, v in u.items():
                if k == "metadata":
                    out["metadata"].update(v or {})
                else:
                    out[k] = v
        return out


class FakeLangfuse:
    def __init__(self):
        self.observations: list[FakeObservation] = []
        self.flushed = 0

    @contextmanager
    def start_as_current_observation(self, **kw):
        obs = FakeObservation(kw)
        self.observations.append(obs)
        yield obs
        obs.ended = True

    def flush(self):
        self.flushed += 1


@pytest.fixture
def langfuse(monkeypatch):
    import langfuse as lf_module

    sessions = []

    def propagate(**kw):
        sessions.append(kw.get("session_id"))
        return nullcontext()

    monkeypatch.setattr(lf_module, "propagate_attributes", propagate)
    fake = FakeLangfuse()
    fake.sessions = sessions
    tracing.reset(fake)
    yield fake
    tracing.reset()


def test_tracing_is_a_no_op_when_off():
    assert not tracing.configured() and tracing.client() is None
    with tracing.observation("x", as_type="generation", run_id=1) as obs:
        assert not obs.active
        obs.update(output="ignored")
        obs.llm_response(object())
    with pytest.raises(ValueError), tracing.observation("y"):
        raise ValueError("still raised")
    tracing.flush()


def test_a_broken_langfuse_never_breaks_the_call(monkeypatch, caplog):
    import langfuse as lf_module

    def boom(**kw):
        raise RuntimeError("cannot start: sk-lf-SECRET")

    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-lf-PUBLIC")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-SECRET")
    monkeypatch.setattr(lf_module, "Langfuse", boom)
    tracing.reset()
    with caplog.at_level(logging.WARNING, logger="klinto.tracing"), tracing.observation("x") as obs:
        assert not obs.active
        result = 42
    assert result == 42
    assert "could not start the client" in caplog.text
    assert "SECRET" not in caplog.text

    class Flaky(FakeLangfuse):
        def start_as_current_observation(self, **kw):
            raise ConnectionError("down")

    tracing.reset(Flaky())
    with tracing.observation("y", run_id=3) as obs:
        assert not obs.active


def fake_anthropic(parsed=None, error=None, text="Done."):
    usage = SimpleNamespace(
        input_tokens=120, output_tokens=40, cache_read_input_tokens=100,
        cache_creation_input_tokens=None,
    )  # fmt: skip

    def call(**kw):
        if error:
            raise error
        return SimpleNamespace(
            stop_reason="end_turn", parsed_output=parsed, model="claude-haiku-5-5", usage=usage,
            content=[SimpleNamespace(type="text", text=text)],
        )  # fmt: skip

    msgs = SimpleNamespace(parse=call, create=call)
    return lambda *a, **k: SimpleNamespace(messages=msgs, beta=SimpleNamespace(messages=msgs))


CTX = {
    "sku_name": "Paneer 200g",
    "store_names": ["Koramangala", "Indiranagar"],
    "evidence": [{"table": "reorder_levels", "row_id": 1, "claim": "Reorder level cut to 2"}],
    "case_id": 12,
    "run_id": 4,
}


def test_communicator_draft_is_traced(langfuse, monkeypatch):
    import anthropic

    parsed = communicator.Draft(subject="Reorder levels", body="Hi Priya")
    monkeypatch.setattr(anthropic, "Anthropic", fake_anthropic(parsed))
    d, model = communicator.draft("email_platform", "raise_reorder_levels", CTX, "llm")
    assert d.subject == "Reorder levels" and model == communicator.MODEL
    [obs] = langfuse.observations
    got = obs.merged()
    assert obs.kw["name"] == "communicator.draft" and obs.kw["as_type"] == "generation"
    assert obs.kw["model"] == communicator.MODEL
    assert got["metadata"]["case_id"] == 12 and got["metadata"]["run_id"] == 4
    assert got["metadata"]["served_by"] == "claude-haiku-5-5"
    assert "latency_ms" in got["metadata"]
    assert got["usage_details"] == {"input": 120, "output": 40, "cache_read_input_tokens": 100}
    assert got["output"] == {"subject": "Reorder levels", "body": "Hi Priya"}
    assert obs.ended and langfuse.sessions == ["run-4"]


def test_communicator_error_is_recorded_and_falls_back(langfuse, monkeypatch):
    import anthropic

    monkeypatch.setattr(anthropic, "Anthropic", fake_anthropic(error=TimeoutError("slow")))
    d, model = communicator.draft("email_platform", "raise_reorder_levels", CTX, "llm")
    assert model is None and d.body.startswith("Hi Priya,")
    got = langfuse.observations[0].merged()
    assert got["level"] == "ERROR" and "TimeoutError" in got["status_message"]


def test_persona_reply_is_traced(langfuse, monkeypatch):
    import anthropic

    monkeypatch.setattr(anthropic, "Anthropic", fake_anthropic(text="Agreed. Priya"))
    cp = Counterparts(None, SimpleNamespace(run_id=7))
    cp.llm = True
    body, model = cp._write(
        "platform_am", {"subject": "S", "body": "B"}, "agreed", "Agreed.", case_id=5
    )
    assert body == "Agreed. Priya" and model == "claude-haiku-5-5"
    [obs] = langfuse.observations
    got = obs.merged()
    assert obs.kw["name"] == "persona.platform_am"
    assert got["metadata"]["case_id"] == 5 and got["metadata"]["run_id"] == 7
    assert got["usage_details"]["input"] == 120


def test_orchestrator_hour_is_a_span(langfuse, monkeypatch):
    monkeypatch.delenv("TEMPORAL_ADDRESS", raising=False)
    orch = Orchestrator.__new__(Orchestrator)
    orch.conn, orch.run_id = None, 9
    now = datetime(2026, 3, 1, 19, tzinfo=UTC)
    orch._hour = lambda: HourReport(now, SimpleNamespace(opened=[1, 2]), findings=[3])
    rep = orch.tick()
    assert rep.now == now
    [obs] = langfuse.observations
    got = obs.merged()
    assert obs.kw["name"] == "orchestrator.hour" and obs.kw["as_type"] == "span"
    assert got["metadata"]["run_id"] == 9 and got["metadata"]["sim_now"] == now.isoformat()
    assert got["output"]["opened"] == 2 and got["output"]["findings"] == 1
    assert langfuse.sessions == ["run-9"]


DELISTED = Injection(
    cause="listing_problem", variant="delisted", skus=["TF-PANEER"],
    stores=["BLR-KOR", "BLR-HL", "BLR-SR"], day=2, hour=10, duration_hours=40,
)  # fmt: skip


def test_investigator_call_is_traced(db, langfuse):
    world = World(short("t_trace_llm", 4, DELISTED), db)
    monitor = Monitor(db, world.run_id)
    for _ in range(2 * 24 + 6):
        world.step(1)
        r = monitor.tick()
    case_id = db.execute("select id from cases where run_id = %s", (world.run_id,)).fetchone()[0]
    facts = gather(db, case_id, r.now)
    parsed = LlmFinding(
        summary="Delisted.",
        causes=[
            LlmCause(
                cause="listing_problem",
                variant="delisted",
                confidence=0.9,
                evidence_ids=["E1"],
                explanation="Listing rows.",
            )  # fmt: skip
        ],
    )
    client = fake_anthropic(parsed)()
    classify_llm(db, facts, client)
    got = langfuse.observations[0].merged()
    assert langfuse.observations[0].kw["name"] == "investigator.classify"
    assert got["metadata"]["case_id"] == case_id and got["metadata"]["run_id"] == world.run_id
    assert got["usage_details"]["output"] == 40
    assert got["output"]["causes"][0]["cause"] == "listing_problem"

    with pytest.raises(RuntimeError):
        classify_llm(db, facts, fake_anthropic(error=RuntimeError("api down"))())
    assert langfuse.observations[1].merged()["level"] == "ERROR"


# -------------------------------------------------------------------- Resend


def test_relay_is_off_unless_all_three_are_set(monkeypatch):
    assert EmailRelay.from_env() is None
    monkeypatch.setenv("RESEND_API_KEY", "re_key")
    monkeypatch.setenv("RESEND_FROM", "Klinto <agent@example.com>")
    assert EmailRelay.from_env() is None
    monkeypatch.setenv("RESEND_TO", "demo@example.com, ops@example.com")
    monkeypatch.setenv("RESEND_REPLY_TO", "replies@example.com")
    relay = EmailRelay.from_env()
    assert relay.to == ("demo@example.com", "ops@example.com")
    assert relay.reply_to == "replies@example.com"
    assert "re_key" not in repr(relay)


def test_subject_tag_round_trip():
    assert tagged_subject(12, "Reorder levels") == "[Klinto case 12] Reorder levels"
    assert tagged_subject(12, "[Klinto case 12] x") == "[Klinto case 12] x"
    assert case_from_subject("Re: RE: [Klinto case 12] Reorder levels") == 12
    assert case_from_subject("Re: [klinto CASE 7]") == 7
    assert case_from_subject("Hello") is None and case_from_subject(None) is None


def test_relay_sends_through_resend(monkeypatch):
    import resend

    sent = []

    def fake_send(params):
        sent.append((resend.api_key, params))
        return {"id": "re_msg_1"}

    monkeypatch.setattr(resend.Emails, "send", fake_send)
    relay = EmailRelay("re_key", "Klinto <a@example.com>", ("demo@example.com",), "r@example.com")
    out = relay.send(12, "platform_am", "Reorder levels too low", "Hi Priya,\n\nbody")
    assert out["id"] == "re_msg_1" and "error" not in out
    key, params = sent[0]
    assert key == "re_key"
    assert params["to"] == ["demo@example.com"] and params["from"] == "Klinto <a@example.com>"
    assert params["subject"] == "[Klinto case 12] Reorder levels too low"
    assert params["reply_to"] == "r@example.com"
    assert (
        params["text"].endswith("Hi Priya,\n\nbody")
        and "platform account manager" in (params["text"])
    )

    def failing(params):
        raise RuntimeError("401 bad key re_key")

    monkeypatch.setattr(resend.Emails, "send", failing)
    out = relay.send(12, "logistics", "Slots", "b")
    assert "id" not in out and "re_key" not in out["error"] and "RuntimeError" in out["error"]


class FakeRelay:
    def __init__(self, result):
        self.result, self.calls = result, []

    def send(self, case_id, counterpart, subject, body):
        self.calls.append((case_id, counterpart, subject))
        return {"provider": "resend", **self.result}


EMAIL = {
    "request": "raise_reorder_levels", "sku": "TF-PANEER", "stores": [], "evidence": [],
    "subject": "Reorder levels too low", "body": "Hi Priya",
}  # fmt: skip


def test_sent_email_is_copied_and_audited(db):
    world, case_id = make_case(db)
    aid = propose_email(db, world, case_id)
    cp = Counterparts(db, world)
    relay = FakeRelay({"id": "re_msg_9"})
    tools = Tools(db, world.run_id, world, cp, relay)
    msg_id = tools.send_email("communicator", world.ts(1), case_id, aid, "platform_am", EMAIL)
    assert relay.calls == [(case_id, "platform_am", "Reorder levels too low")]
    row = db.execute("select external_id, source from messages where id = %s", (msg_id,))
    assert row.fetchone() == ("re_msg_9", "sim")
    action, details = db.execute(
        "select action, details from audit_log where case_id = %s and action like 'email_%%'",
        (case_id,),
    ).fetchone()
    assert action == "email_relayed" and details["id"] == "re_msg_9"
    assert details["action_id"] == aid and details["message_id"] == msg_id

    # A Resend failure is audited and the simulated email still went out.
    tools = Tools(db, world.run_id, world, cp, FakeRelay({"error": "RuntimeError: down"}))
    msg2 = tools.send_email("communicator", world.ts(1), case_id, aid, "platform_am", EMAIL)
    assert msg2 > msg_id
    row = db.execute(
        "select details from audit_log where case_id = %s and action = 'email_relay_failed'",
        (case_id,),
    ).fetchone()
    assert row[0]["error"] == "RuntimeError: down"


def test_no_relay_means_no_copy(db):
    world, case_id = make_case(db)
    tools = Tools(db, world.run_id, world, Counterparts(db, world))
    tools.send_email("communicator", world.ts(1), case_id, None, "platform_am", EMAIL)
    assert not db.execute(
        "select 1 from audit_log where case_id = %s and action like 'email_relay%%'", (case_id,)
    ).fetchone()


SECRET_BYTES = b"klinto-test-webhook-secret-bytes"
SECRET = "whsec_" + base64.b64encode(SECRET_BYTES).decode()


def signed(payload: dict, secret: bytes = SECRET_BYTES, ts: int | None = None):
    body = json.dumps(payload)
    msg_id, stamp = "msg_2abc", str(ts or int(time.time()))
    sig = hmac.new(secret, f"{msg_id}.{stamp}.{body}".encode(), hashlib.sha256).digest()
    headers = {
        "svix-id": msg_id,
        "svix-timestamp": stamp,
        "svix-signature": "v1," + base64.b64encode(sig).decode(),
        "content-type": "application/json",
    }
    return body, headers


def received(subject: str, email_id: str = "rcv_1", text: str | None = "Will do. Priya") -> dict:
    data = {
        "email_id": email_id, "created_at": "2026-12-11T10:00:00Z", "from": "priya@example.com",
        "to": ["klinto@example.com"], "subject": subject, "attachments": [],
    }  # fmt: skip
    if text is not None:
        data["text"] = text
    return {"type": "email.received", "created_at": "2026-12-11T10:00:00Z", "data": data}


def test_inbound_endpoint_is_off_without_resend(client):
    r = client.post("/api/inbound/resend", json=received("[Klinto case 1] x"))
    assert r.status_code == 404


def test_inbound_reply_is_verified_and_filed(db, client, monkeypatch):
    monkeypatch.setenv("RESEND_WEBHOOK_SECRET", SECRET)
    world, case_id = make_case(db)
    aid = propose_email(db, world, case_id)
    Tools(db, world.run_id, world, Counterparts(db, world), FakeRelay({"id": "re_out"})).send_email(
        "communicator", world.ts(1), case_id, aid, "platform_am", EMAIL
    )  # fmt: skip
    db.commit()
    payload = received(f"Re: [Klinto case {case_id}] Reorder levels too low")

    body, headers = signed(payload, secret=b"some-other-secret")
    assert client.post("/api/inbound/resend", content=body, headers=headers).status_code == 401
    body, headers = signed(payload, ts=int(time.time()) - 3600)  # replayed: too old
    assert client.post("/api/inbound/resend", content=body, headers=headers).status_code == 401
    unsigned = {k: v for k, v in headers.items() if not k.startswith("svix")}
    assert client.post("/api/inbound/resend", content=body, headers=unsigned).status_code == 401

    body, headers = signed(payload)
    r = client.post("/api/inbound/resend", content=body, headers=headers)
    assert r.status_code == 200 and r.json()["stored"] and r.json()["case_id"] == case_id
    row = db.execute(
        "select direction, counterpart, source, sender, body, action_id, external_id, outcome"
        " from messages where id = %s",
        (r.json()["message_id"],),
    ).fetchone()
    assert row == ("in", "platform_am", "email", "priya@example.com", "Will do. Priya", aid,
                   "rcv_1", None)  # fmt: skip
    # Resend retries a webhook it thinks failed: the reply is stored once.
    body, headers = signed(payload)
    r = client.post("/api/inbound/resend", content=body, headers=headers)
    assert r.status_code == 200 and not r.json()["stored"]
    # It shows with the case.
    detail = client.get(f"/api/cases/{case_id}").json()
    assert [m["source"] for m in detail["messages"] if m["direction"] == "in"].count("email") == 1


def test_inbound_matching(db, monkeypatch):
    world, case_id = make_case(db)
    assert not inbound.store_reply(db, received("No tag here"))["stored"]
    assert inbound.store_reply(db, received("[Klinto case 999999] x"))["reason"].startswith(
        "no case"
    )
    assert not inbound.store_reply(db, {"type": "email.sent", "data": {}})["stored"]
    # Without the text in the event, the body is fetched (here: faked) by email id.
    out = inbound.store_reply(
        db,
        received(f"[Klinto case {case_id}] x", email_id="rcv_2", text=None),
        fetch=lambda eid: f"fetched {eid}",
    )
    assert out["stored"]
    body, cp = db.execute(
        "select body, counterpart from messages where id = %s", (out["message_id"],)
    ).fetchone()
    assert body == "fetched rcv_2" and cp == "platform_am"


def test_unverified_inbound_when_no_secret(db, client, monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "re_key")
    world, case_id = make_case(db)
    db.commit()
    r = client.post("/api/inbound/resend", json=received(f"[Klinto case {case_id}] hi"))
    assert r.status_code == 200 and r.json()["stored"]
    assert client.post("/api/inbound/resend", content=b"not json").status_code == 400


# --------------------------------------------------------------------- Clerk

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ISSUER = "https://klinto-test.clerk.accounts.dev"


def jwks() -> dict:
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key(), as_dict=True)
    return {"keys": [{**jwk, "kid": "k1", "use": "sig", "alg": "RS256"}]}


def token(key=KEY, kid="k1", **claims) -> str:
    now = int(time.time())
    body = {"sub": "user_2abc", "iss": ISSUER, "iat": now, "nbf": now, "exp": now + 300}
    body.update(claims)
    return jwt.encode(body, key, algorithm="RS256", headers={"kid": kid})


@pytest.fixture
def clerk(monkeypatch):
    calls = []

    def fetch_data(self):
        calls.append(self.uri)
        return jwks()

    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", fetch_data)
    monkeypatch.setenv("CLERK_JWKS_URL", f"{ISSUER}/.well-known/jwks.json")
    monkeypatch.setenv("CLERK_ISSUER", ISSUER)
    auth._clients.clear()
    yield calls
    auth._clients.clear()


def bearer(t: str) -> dict:
    return {"Authorization": f"Bearer {t}"}


def test_approval_without_clerk_uses_the_body_name(db, client):
    world, case_id = make_case(db)
    aid = propose_email(db, world, case_id)
    db.commit()
    assert client.post(f"/api/cases/{case_id}/approve", json={}).status_code == 422
    assert client.post(f"/api/cases/{case_id}/approve", json={"approver": ""}).status_code == 422
    r = client.post(f"/api/cases/{case_id}/approve", json={"approver": "Asha"})
    assert r.status_code == 200 and r.json()["decided"] == [aid]
    assert db.execute("select approved_by from actions where id = %s", (aid,)).fetchone()[0] == (
        "Asha"
    )


def test_clerk_rejects_missing_and_bad_tokens(db, client, clerk):
    world, case_id = make_case(db)
    propose_email(db, world, case_id)
    db.commit()
    url = f"/api/cases/{case_id}/approve"
    r = client.post(url, json={"approver": "Asha"})
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
    for bad in (
        "not-a-jwt",
        token(key=OTHER_KEY),  # signed by someone else
        token(exp=int(time.time()) - 3600),  # expired
        token(iss="https://evil.example.com"),  # wrong issuer
        token(kid="unknown"),  # no such key
    ):
        r = client.post(url, json={"approver": "Asha"}, headers=bearer(bad))
        assert r.status_code == 401, bad
    r = client.post(f"/api/cases/{case_id}/reject", json={"approver": "Asha"})
    assert r.status_code == 401
    assert (
        db.execute(
            "select count(*) from actions where case_id = %s and status = 'proposed'", (case_id,)
        ).fetchone()[0]
        == 1
    )


def test_clerk_approver_is_the_signed_in_person(db, client, clerk):
    world, case_id = make_case(db)
    aid = propose_email(db, world, case_id)
    db.commit()
    r = client.post(
        f"/api/cases/{case_id}/approve",
        json={"approver": "Somebody Else"},
        headers=bearer(token(name="Asha Rao", email="asha@example.com")),
    )
    assert r.status_code == 200 and r.json()["decided"] == [aid]
    assert db.execute("select approved_by from actions where id = %s", (aid,)).fetchone()[0] == (
        "Asha Rao"
    )
    # Keys are cached: a second approval does not fetch the JWKS again.
    aid2 = propose_email(db, world, case_id)
    db.commit()
    r = client.post(f"/api/cases/{case_id}/reject", json={}, headers=bearer(token()))
    assert r.status_code == 200 and r.json()["decided"] == [aid2]
    assert db.execute("select approved_by from actions where id = %s", (aid2,)).fetchone()[0] == (
        "user_2abc"
    )
    assert len(clerk) == 1


def test_clerk_authorized_parties_and_outage(clerk, monkeypatch):
    monkeypatch.setenv("CLERK_AUTHORIZED_PARTIES", "http://localhost:3000, https://klinto.app")
    assert auth.approver("Bearer " + token(azp="https://klinto.app", email="a@b.co")) == "a@b.co"
    with pytest.raises(auth.AuthError) as e:
        auth.approver("Bearer " + token(azp="https://evil.example.com"))
    assert e.value.status == 401

    def down(self):
        raise jwt.PyJWKClientConnectionError("unreachable")

    monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", down)
    auth._clients.clear()
    with pytest.raises(auth.AuthError) as e:
        auth.approver("Bearer " + token())
    assert e.value.status == 503


def test_approver_name_from_claims():
    assert auth.approver_name({"sub": "u1", "first_name": "Asha", "last_name": "Rao"}) == (
        "Asha Rao"
    )
    assert auth.approver_name({"sub": "u1", "primary_email_address": "a@b.co"}) == "a@b.co"
    assert auth.approver_name({"sub": "u1", "name": "  "}) == "u1"
