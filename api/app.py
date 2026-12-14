"""HTTP + WebSocket API for the Klinto UI.

uv run uvicorn api.app:app --reload --port 8000
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import queue
import threading
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

from agent import tracing
from agent.approvals import decide
from agent.tools import GuardrailError
from api import auth, inbound, ratelimit
from api import queries as q
from api.ask import AskError, ask
from api.evals import eval_summaries
from api.live import MAX_SPEED, SHUFFLE, LiveRun, default_jump, scenarios
from db.connection import database_url

log = logging.getLogger("klinto.api")

TEST_DB = os.environ.get("KLINTO_API_TEST_DB") == "1"
live = LiveRun(test_db=TEST_DB)
pool: ConnectionPool | None = None
# Ask Klinto's own connection when ASK_DATABASE_URL is set: a login that can only read and cannot
# see the truth schema (deploy/sql/ask_reader.sql). Without it Ask shares the main pool, still
# inside a read-only transaction.
ask_pool: ConnectionPool | None = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global pool, ask_pool
    pool = ConnectionPool(database_url(test=TEST_DB), min_size=1, max_size=8, open=True)
    ask_url = os.environ.get("ASK_DATABASE_URL", "").strip()
    if ask_url and not TEST_DB:
        ask_pool = ConnectionPool(ask_url, min_size=0, max_size=4, open=True)
    yield
    live.stop()
    pool.close()
    if ask_pool is not None:
        ask_pool.close()
    tracing.flush()


app = FastAPI(title="Klinto API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[os.environ.get("WEB_ORIGIN", "http://localhost:3000")],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _run_or_404(conn, run_id: int) -> dict:
    run = q.run(conn, run_id)
    if run is None:
        raise HTTPException(404, f"Run {run_id} not found")
    return run


@app.get("/api/scenarios")
def list_scenarios() -> list[dict]:
    return [
        {
            "name": name,
            "description": " ".join(sc.description.split()),
            "days": sc.days,
            "jump_to_hour": default_jump(sc),
            "platforms": list(sc.platforms),
        }
        for name, sc in scenarios().items()
    ] + [
        {
            "name": SHUFFLE,
            "description": "A random problem on a random product, hidden until you reveal it.",
            "days": None,
            # SwiftCart, or SwiftCart and Minuto when the problem lands on Minuto.
            "platforms": ["swiftcart", "minuto"],
            "jump_to_hour": None,
        }
    ]


@app.get("/api/runs")
def list_runs() -> list[dict]:
    with pool.connection() as conn:
        return q.runs(conn)


class StartLive(BaseModel):
    scenario: str
    speed: float = Field(default=1.0, gt=0, le=MAX_SPEED)
    jump_to_hour: int | None = Field(default=None, ge=0)


class ControlLive(BaseModel):
    paused: bool | None = None
    speed: float | None = Field(default=None, gt=0, le=MAX_SPEED)


@app.get("/api/live")
def live_state() -> dict:
    return asdict(live.state())


@app.post("/api/live")
def start_live(body: StartLive) -> dict:
    if body.scenario != SHUFFLE and body.scenario not in scenarios():
        raise HTTPException(404, f"No scenario named '{body.scenario}'")
    try:
        live.start(body.scenario, body.speed, body.jump_to_hour)
    except RuntimeError as e:
        raise HTTPException(500, str(e)) from e
    return asdict(live.state())


@app.post("/api/live/reveal")
def reveal_live() -> dict:
    live.reveal()
    return asdict(live.state())


@app.post("/api/live/control")
def control_live(body: ControlLive) -> dict:
    live.control(paused=body.paused, speed=body.speed)
    return asdict(live.state())


@app.get("/api/runs/{run_id}/overview")
def overview(run_id: int) -> dict:
    with pool.connection() as conn:
        run = _run_or_404(conn, run_id)
        stores = q.store_status(conn, run_id, run["sim_now"])
        cases = q.cases(conn, run_id, run["sim_now"])
        net = q.network(conn, run_id, run["sim_now"])
        activity = q.activity(conn, run_id)
        lines = q.agent_lines(conn, run_id)
        ad_waste = q.ad_spend_while_out(conn, run_id)
    counts = {
        k: sum(s["status"] == k for s in stores) for k in ("fine", "at_risk", "out", "failing")
    }
    active = [c for c in cases if c["status"] in q.ACTIVE]
    return {
        "run": run,
        "stores": stores,
        "counts": counts,
        "cases": cases,
        "active_cases": len(active),
        "lost_revenue_est": sum(c["lost_revenue_est"] for c in cases),
        "ad_spend_while_out": ad_waste,
        "activity": activity,
        "agent_lines": lines,
        **net,
    }


@app.get("/api/runs/{run_id}/pulse")
def pulse(run_id: int) -> list[dict]:
    with pool.connection() as conn:
        run = _run_or_404(conn, run_id)
        return q.pulse(conn, run_id, run["sim_now"])


@app.get("/api/runs/{run_id}/log")
def run_log(run_id: int) -> list[dict]:
    """Every agent action in the run, newest first (the overview carries only the latest few)."""
    with pool.connection() as conn:
        _run_or_404(conn, run_id)
        return q.activity(conn, run_id, limit=2000)


@app.get("/api/runs/{run_id}/agents")
def run_agents(run_id: int) -> list[dict]:
    """Counts of what each agent did in the run, for the Agents drawer."""
    with pool.connection() as conn:
        _run_or_404(conn, run_id)
        return q.agent_counts(conn, run_id)


@app.get("/api/runs/{run_id}/cases")
def run_cases(run_id: int) -> list[dict]:
    with pool.connection() as conn:
        run = _run_or_404(conn, run_id)
        return q.cases(conn, run_id, run["sim_now"])


@app.get("/api/cases/{case_id}")
def case(case_id: int) -> dict:
    with pool.connection() as conn:
        detail = q.case_detail(conn, case_id)
    if detail is None:
        raise HTTPException(404, f"Case {case_id} not found")
    return detail


@app.get("/api/runs/{run_id}/ads")
def ads(run_id: int) -> dict:
    with pool.connection() as conn:
        run = _run_or_404(conn, run_id)
        return {"run": run, **q.ads(conn, run_id, run["sim_now"])}


@app.get("/api/runs/{run_id}/insights")
def insights(run_id: int) -> dict:
    with pool.connection() as conn:
        run = _run_or_404(conn, run_id)
        return {"run": run, **q.insights(conn, run_id)}


class Turn(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    text: str = Field(max_length=8000)


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    case_id: int | None = None
    history: list[Turn] = Field(default_factory=list, max_length=12)


def _ask_allowed(request: Request, authorization: str | None, forwarded_for: str | None) -> None:
    """Sign-in (when Clerk is on) and the rate limit, for both Ask endpoints."""
    if auth.enabled():
        try:
            auth.verify(authorization)
        except auth.AuthError as e:
            headers = {"WWW-Authenticate": "Bearer"} if e.status == 401 else None
            raise HTTPException(e.status, e.detail, headers=headers) from e
    who = ratelimit.visitor(forwarded_for, request.client.host if request.client else None)
    wait = ratelimit.ask_limiter.check(who)
    if wait is not None:
        raise HTTPException(
            429,
            f"Too many questions. Try again in {round(wait)} seconds.",
            headers={"Retry-After": str(round(wait))},
        )


@app.post("/api/runs/{run_id}/ask")
def ask_run(
    run_id: int,
    body: Question,
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    x_forwarded_for: Annotated[str | None, Header()] = None,
) -> dict:
    """Ask Klinto a question about this run. Read-only: the model looks the answer up with the
    same queries the UI uses. 503 with a plain message when no model key is set. Needs a
    sign-in when Clerk is on; 429 past the rate limit (api.ratelimit)."""
    _ask_allowed(request, authorization, x_forwarded_for)
    with (ask_pool or pool).connection() as conn:
        try:
            return ask(
                conn,
                run_id,
                body.question,
                case_id=body.case_id,
                history=[t.model_dump() for t in body.history],
            )
        except AskError as e:
            raise HTTPException(e.status, str(e)) from e


@app.post("/api/runs/{run_id}/ask/stream")
def ask_run_stream(
    run_id: int,
    body: Question,
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    x_forwarded_for: Annotated[str | None, Header()] = None,
) -> StreamingResponse:
    """The same as /ask, streamed as JSON lines while the answer is written:
    {"type": "tool", "tool": ...} for each lookup, {"type": "text", "text": ...} for each piece
    of the answer (Gemini; Claude's comes whole), then {"type": "done", "answer", "tools",
    "model"} or {"type": "error", "status", "detail"}. The final answer replaces the pieces."""
    _ask_allowed(request, authorization, x_forwarded_for)
    with pool.connection() as conn:
        _run_or_404(conn, run_id)
    events: queue.Queue = queue.Queue()

    def work() -> None:
        try:
            with (ask_pool or pool).connection() as conn:
                out = ask(
                    conn,
                    run_id,
                    body.question,
                    case_id=body.case_id,
                    history=[t.model_dump() for t in body.history],
                    on_event=lambda kind, value: events.put(
                        {"type": kind, ("tool" if kind == "tool" else "text"): value}
                    ),
                )
            events.put({"type": "done", **{k: out[k] for k in ("answer", "tools", "model")}})
        except AskError as e:
            events.put({"type": "error", "status": e.status, "detail": str(e)})
        except Exception:
            log.exception("ask stream failed")
            detail = "Ask could not answer. Try again."
            events.put({"type": "error", "status": 500, "detail": detail})
        finally:
            events.put(None)

    threading.Thread(target=work, name="ask-stream", daemon=True).start()

    def lines():
        while (item := events.get()) is not None:
            yield json.dumps(item, ensure_ascii=False) + "\n"

    return StreamingResponse(
        lines(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class Decision(BaseModel):
    # Required unless Clerk sign-in is on (CLERK_JWKS_URL), which takes the name from the token.
    approver: str | None = Field(default=None, min_length=1, max_length=80)
    action_ids: list[int] | None = None
    edits: dict[int, dict] | None = None


@app.post("/api/cases/{case_id}/approve")
def approve(
    case_id: int, body: Decision, authorization: Annotated[str | None, Header()] = None
) -> dict:
    return _decide(case_id, body, True, authorization)


@app.post("/api/cases/{case_id}/reject")
def reject(
    case_id: int, body: Decision, authorization: Annotated[str | None, Header()] = None
) -> dict:
    return _decide(case_id, body, False, authorization)


def _approver(body: Decision, authorization: str | None) -> str:
    """With Clerk on, the signed-in person (the body's name is ignored); else the body's name."""
    if auth.enabled():
        try:
            return auth.approver(authorization)
        except auth.AuthError as e:
            headers = {"WWW-Authenticate": "Bearer"} if e.status == 401 else None
            raise HTTPException(e.status, e.detail, headers=headers) from e
    if body.approver is None:
        raise HTTPException(422, "approver: an approval needs the approver's name")
    return body.approver


def _decide(case_id: int, body: Decision, yes: bool, authorization: str | None = None) -> dict:
    who = _approver(body, authorization)
    with pool.connection() as conn:
        try:
            ids = decide(conn, case_id, who, yes, body.action_ids, body.edits)
        except GuardrailError as e:
            raise HTTPException(403, str(e)) from e
        except LookupError as e:
            raise HTTPException(404, str(e)) from e
    live.nudge()
    return {"case_id": case_id, "decided": ids, "approved": yes}


@app.post("/api/inbound/resend")
async def inbound_resend(request: Request) -> dict:
    """Resend's inbound-email webhook: files a real reply on its case (shown, never simulated)."""
    if not inbound.enabled():
        raise HTTPException(404, "Inbound email is not configured")
    raw = await request.body()
    try:
        event = inbound.verify(raw, request.headers)
    except inbound.InboundError as e:
        raise HTTPException(e.status, e.detail) from e

    def store() -> dict:
        with pool.connection() as conn:
            return inbound.store_reply(conn, event)

    result = await run_in_threadpool(store)
    if result.get("stored"):
        live.nudge()
    return result


@app.get("/api/evals")
def evals() -> list[dict]:
    """Summaries of the latest saved eval results (real runs only; see evals/results/)."""
    return eval_summaries()


@app.websocket("/api/ws/live")
async def live_socket(ws: WebSocket) -> None:
    """Sends the live state whenever it changes, so the UI knows when to refetch."""
    await ws.accept()
    sent = -1
    try:
        while True:
            state = live.state()
            if state.version != sent:
                await ws.send_json(asdict(state))
                sent = state.version
            await asyncio.sleep(0.25)
    except WebSocketDisconnect:
        return


@app.get("/api/runs/{run_id}/platforms")
def run_platforms(run_id: int) -> dict:
    """The run's platforms side by side (SwiftCart alone unless the scenario added Minuto)."""
    with pool.connection() as conn:
        run = _run_or_404(conn, run_id)
        return {"run": run, **q.platforms(conn, run_id)}


@app.get("/api/runs/{run_id}/report")
def weekly_reports(run_id: int) -> list[dict]:
    """The run's weekly insights reports (agent/learn.py), oldest first."""
    with pool.connection() as conn:
        run = _run_or_404(conn, run_id)
        return q.reports(conn, run_id, run["sim_now"])
