"""Learner: which causes keep coming back, which stores and products are fragile, and which
contacts answer. The "Learn" step of the agent flow.

Reads the app tables only (cases, alerts, findings, actions, messages, store_hourly), never
`truth`. Every number in a report comes from a query here; the markdown summary is written by
code from those numbers, with no model involved.

- Recurring causes: per cause, the cases that reported it (a stacked cause counts for each), the
  cases where it was the primary cause, and repeats. A case repeats a cause when an earlier case
  for the same SKU, opened up to REPEAT_WINDOW before it, reported the same cause in its latest
  finding.
- Fragile stores and SKUs: hours out of stock (store x product hours), cases and repeat cases.
- Contacts (platform account manager, logistics partner, platform support): requests sent,
  replies and their outcome, median hours from our email to their reply, and median hours from
  approval to the case's next recovery (from sending, for support tickets, which need no
  approval).
- Weekly report: one per simulated week, Monday 00:00 to Monday 00:00 in the sim's timezone,
  stored in insights_reports. The Orchestrator writes each week as the clock crosses into the
  next, and the last (partial) week when the run ends.

The Investigator calls `find_repeats`, so a case file says when its cause has come back.

Platforms: a case is one SKU on one platform, so a repeat is the same SKU, cause and platform.
The weekly report breaks out per platform (cases, hours out, repeats: which platform runs out
more) and per platform contact (which account manager agrees, asks for more, and how fast).
"""

from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import median

import psycopg
from psycopg.types.json import Jsonb

from sim.config import TZ

REPEAT_WINDOW = timedelta(days=7)
WEEK = timedelta(days=7)
TOP = 5  # rows per list in the markdown summary (the body keeps them all)
COUNTERPARTS = {
    "platform_am": "Platform account manager",
    "logistics": "Logistics partner",
    "support": "Platform support",
}


def _rows(conn: psycopg.Connection, sql: str, params: tuple | dict) -> list[dict]:
    cur = conn.execute(sql, params)
    cols = [c.name for c in cur.description]
    return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]


def _t(ts: datetime) -> str:
    return f"{ts.astimezone(TZ):%a %d %b %H:%M}"


def _hours(a: datetime, b: datetime) -> float:
    return (b - a).total_seconds() / 3600


def _median(xs: list[float]) -> float | None:
    return round(median(xs), 1) if xs else None


def _label(cause: str) -> str:
    from agent.investigator import LABEL  # here, not at the top: the Investigator imports us

    return LABEL.get(cause, cause)


def week_start(ts: datetime) -> datetime:
    """Monday 00:00 (sim timezone) of the week ts falls in."""
    local = ts.astimezone(TZ)
    return (local - timedelta(days=local.weekday())).replace(
        hour=0, minute=0, second=0, microsecond=0
    )


# ------------------------------------------------------------------ cases and repeats


def _cases(conn: psycopg.Connection, run_id: int, sku_id: int | None = None) -> list[dict]:
    """Cases with their latest finding and alerting stores, each marked with its repeats:
    {cause: earlier case row} for every cause an earlier case of the same SKU also reported."""
    rows = _rows(
        conn,
        """
        select c.id, c.sku_id, c.platform, k.code as sku, k.name as sku_name, c.opened_at,
               c.recovered_at, f.id as finding_id, f.primary_cause, f.causes, f.responsible,
               coalesce((select array_agg(distinct a.store_id) from alerts a
                          where a.case_id = c.id), '{}') as store_ids
        from cases c
        join skus k on k.id = c.sku_id
        left join lateral (
          select id, primary_cause, causes, responsible from findings
          where case_id = c.id order by sim_ts desc, id desc limit 1
        ) f on true
        where c.run_id = %(run)s and (%(sku)s::bigint is null or c.sku_id = %(sku)s)
        order by c.opened_at, c.id
        """,
        {"run": run_id, "sku": sku_id},
    )
    for r in rows:
        r["variants"] = {x["cause"]: x.get("variant") for x in (r["causes"] or [])}
    for r in rows:
        r["repeats"] = {}
        for cause in r["variants"]:
            prev = _earlier(r, cause, rows)
            if prev:
                r["repeats"][cause] = prev
    return rows


def _earlier(case: dict, cause: str, rows: list[dict]) -> dict | None:
    """The latest earlier case of the same SKU on the same platform, within REPEAT_WINDOW, that
    reported `cause`."""
    hits = [
        e
        for e in rows
        if e["sku_id"] == case["sku_id"]
        and e.get("platform") == case.get("platform")
        and e["id"] != case["id"]
        and case["opened_at"] - REPEAT_WINDOW <= e["opened_at"] < case["opened_at"]
        and cause in e["variants"]
    ]
    return max(hits, key=lambda e: (e["opened_at"], e["id"])) if hits else None


@dataclass
class Repeat:
    cause: str
    variant: str | None  # the earlier case's variant of that cause
    case_id: int
    finding_id: int
    opened_at: datetime

    @property
    def note(self) -> str:
        return f"case {self.case_id} ({_label(self.cause).lower()}, opened {_t(self.opened_at)})"

    @property
    def claim(self) -> str:
        return (
            f"Repeat: case {self.case_id} for this product, opened {_t(self.opened_at)},"
            f" had the same cause ({_label(self.cause)})"
        )

    def to_dict(self) -> dict:
        return {
            "cause": self.cause,
            "variant": self.variant,
            "case_id": self.case_id,
            "finding_id": self.finding_id,
            "opened_at": self.opened_at.isoformat(),
        }


def find_repeats(
    conn: psycopg.Connection, run_id: int, case_id: int, causes: list[str]
) -> list[Repeat]:
    """For each cause just found on a case: the earlier case of the same SKU (opened within
    REPEAT_WINDOW before this one) whose latest finding reported the same cause, if any."""
    row = conn.execute(
        "select sku_id, opened_at, platform from cases where id = %s", (case_id,)
    ).fetchone()
    if row is None:
        return []
    case = {"id": case_id, "sku_id": row[0], "opened_at": row[1], "platform": row[2]}
    rows = [r for r in _cases(conn, run_id, row[0]) if r["id"] != case_id and r["finding_id"]]
    out = []
    for cause in dict.fromkeys(causes):
        prev = _earlier(case, cause, rows)
        if prev:
            out.append(
                Repeat(
                    cause,
                    prev["variants"][cause],
                    prev["id"],
                    prev["finding_id"],
                    prev["opened_at"],
                )
            )
    return out


# ------------------------------------------------------------------ contacts


def _who(m: dict) -> str:
    if m["counterpart"] == "logistics":
        return "logistics"
    return "support" if m["kind"] == "raise_ticket" else "platform_am"


def _platform_of(m: dict) -> str | None:
    """Whose account manager or support desk a message was with (None: the logistics partner)."""
    if m["counterpart"] == "logistics":
        return None
    return m.get("platform") or "swiftcart"


def contacts(
    conn: psycopg.Connection,
    run_id: int,
    start: datetime | None = None,
    end: datetime | None = None,
    platform: str | None = None,
) -> list[dict]:
    """Per counterpart, for the requests we sent in [start, end) (the whole run by default).

    platform: only that platform's account manager and support desk (logistics drops out)."""
    msgs = _rows(
        conn,
        """
        select m.*, a.kind, a.approved_at, a.executed_at
        from messages m
        left join actions a on a.id = m.action_id
        where m.run_id = %s
        order by m.sim_ts, m.id
        """,
        (run_id,),
    )
    if platform is not None:
        msgs = [m for m in msgs if _platform_of(m) == platform]
    # Every time the Monitor saw a case recover (a reopened case can recover more than once).
    recovered: dict[int, list[datetime]] = defaultdict(list)
    for case_id, ts in conn.execute(
        "select case_id, sim_ts from audit_log where run_id = %s and action = 'case_recovered'"
        " order by sim_ts",
        (run_id,),
    ):
        recovered[case_id].append(ts)
    # Pair each reply with the earliest unanswered email of the same action (or, for messages
    # outside any action, of the same case and counterpart).
    waiting: dict[object, deque] = defaultdict(deque)
    sent = []
    for m in msgs:
        if m.get("source", "sim") != "sim":
            continue  # a real email reply is shown on the case but never drives the simulation
        key = m["action_id"] or ("case", m["case_id"], m["counterpart"])
        if m["direction"] == "out":
            m["reply"] = None
            waiting[key].append(m)
            sent.append(m)
        elif waiting[key]:
            waiting[key].popleft()["reply"] = m

    stats = {
        k: {"requests": 0, "replies": 0, "agreed": 0, "needs_more": 0, "declined": 0}
        for k in COUNTERPARTS
    }
    reply_h: dict[str, list[float]] = defaultdict(list)
    recover_h: dict[str, dict[int, float]] = defaultdict(dict)
    for o in sent:
        if (start and o["sim_ts"] < start) or (end and o["sim_ts"] >= end):
            continue
        who = _who(o)
        s = stats[who]
        s["requests"] += 1
        r = o["reply"]
        if r is not None:
            s["replies"] += 1
            if r["outcome"] in ("agreed", "needs_more", "declined"):
                s[r["outcome"]] += 1
            reply_h[who].append(_hours(o["sim_ts"], r["sim_ts"]))
        # Approval (or sending, for tickets) to the case's first recovery after it.
        t0 = o["approved_at"] or o["executed_at"]
        back = next((ts for ts in recovered[o["case_id"]] if t0 and ts >= t0), None)
        if o["action_id"] and back:
            recover_h[who][o["action_id"]] = _hours(t0, back)
    return [
        {
            "counterpart": k,
            "label": label,
            **stats[k],
            "awaiting_reply": stats[k]["requests"] - stats[k]["replies"],
            "median_reply_hours": _median(reply_h[k]),
            "median_hours_approval_to_recovery": _median(list(recover_h[k].values())),
            "recoveries_linked": len(recover_h[k]),
        }
        for k, label in COUNTERPARTS.items()
    ]


def platform_names(conn: psycopg.Connection, run_id: int) -> dict[str, str]:
    """Platform code -> name, in the run's order (SwiftCart alone for older runs)."""
    from agent.platforms import run_platforms

    return {code: p.name for code, p in run_platforms(conn, run_id).items()}


def contacts_by_platform(
    conn: psycopg.Connection,
    run_id: int,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[dict]:
    """Each platform's account manager and support desk, side by side (which answers faster,
    which asks for more evidence). The logistics partner is the brand's, shared: left out."""
    out = []
    for code, name in platform_names(conn, run_id).items():
        for c in contacts(conn, run_id, start, end, platform=code):
            if c["counterpart"] == "logistics":
                continue
            label = f"{name} {c['label'].removeprefix('Platform ')}"
            out.append({**c, "platform": code, "platform_name": name, "label": label})
    return out


def by_platform(
    conn: psycopg.Connection, run_id: int, cases: list[dict], start: datetime, until: datetime
) -> list[dict]:
    """Per platform: cases opened, repeats, hours out of stock, stores and products hit."""
    names = platform_names(conn, run_id)
    hours = {
        code: (n, st, sk)
        for code, n, st, sk in conn.execute(
            """
            select s.platform, count(*), count(distinct h.store_id), count(distinct h.sku_id)
            from store_hourly h join stores s on s.id = h.store_id
            where h.run_id = %s and h.ts >= %s and h.ts < %s and not h.available
            group by s.platform
            """,
            (run_id, start, until),
        )
    }
    rows = []
    for code, name in names.items():
        mine = [c for c in cases if c.get("platform", "swiftcart") == code]
        n, st, sk = hours.get(code, (0, 0, 0))
        rows.append(
            {
                "platform": code,
                "name": name,
                "cases_opened": len(mine),
                "repeat_cases": sum(1 for c in mine if c["repeats"]),
                "platform_responsible_cases": sum(
                    1 for c in mine if c.get("responsible") in ("platform", "shared")
                ),
                "hours_out": n,
                "stores_hit": st,
                "skus_hit": sk,
            }
        )
    return rows


# ------------------------------------------------------------------ weekly report


def build(conn: psycopg.Connection, run_id: int, start: datetime, now: datetime) -> dict:
    """The numbers for the week from `start`, as far as the simulated clock `now` has got."""
    end = start + WEEK
    run_end = conn.execute(
        "select starts_at + make_interval(hours => hours) from sim_runs where id = %s", (run_id,)
    ).fetchone()[0]
    until = min(end, now)
    stores = {
        r[0]: (r[1], r[2])
        for r in conn.execute("select id, code, area from stores where run_id = %s", (run_id,))
    }
    cases = [c for c in _cases(conn, run_id) if start <= c["opened_at"] < end]
    out_hours = conn.execute(
        """
        select store_id, sku_id, count(*) from store_hourly
        where run_id = %s and ts >= %s and ts < %s and not available
        group by store_id, sku_id
        """,
        (run_id, start, until),
    ).fetchall()
    skus = {
        r[0]: (r[1], r[2])
        for r in conn.execute("select id, code, name from skus where run_id = %s", (run_id,))
    }

    # Recurring causes
    by_cause: dict[str, dict] = {}
    for c in cases:
        for cause in c["variants"]:
            b = by_cause.setdefault(
                cause,
                {"cause": cause, "label": _label(cause), "cases": 0, "primary": 0, "repeats": 0,
                 "repeat_of": [], "skus": {}, "stores": {}},
            )  # fmt: skip
            rep = cause in c["repeats"]
            b["cases"] += 1
            b["primary"] += cause == c["primary_cause"]
            b["repeats"] += rep
            if rep:
                b["repeat_of"].append({"case_id": c["id"], "earlier": c["repeats"][cause]["id"]})
            k = b["skus"].setdefault(
                c["sku"], {"sku": c["sku"], "name": c["sku_name"], "cases": 0, "repeats": 0}
            )
            k["cases"] += 1
            k["repeats"] += rep
            for sid in c["store_ids"]:
                code, area = stores[sid]
                s = b["stores"].setdefault(
                    code, {"store": code, "area": area, "cases": 0, "repeats": 0}
                )
                s["cases"] += 1
                s["repeats"] += rep
    order = lambda d: (-d["cases"], -d["repeats"], d.get("sku") or d.get("store"))  # noqa: E731
    causes = sorted(by_cause.values(), key=lambda b: (-b["cases"], -b["repeats"], b["cause"]))
    for b in causes:
        b["skus"] = sorted(b["skus"].values(), key=order)
        b["stores"] = sorted(b["stores"].values(), key=order)

    # Fragile stores and SKUs
    st: dict[int, dict] = {}
    sk: dict[int, dict] = {}
    for store_id, sku_id, n in out_hours:
        st.setdefault(store_id, {"hours_out": 0, "cases": 0, "repeat_cases": 0})["hours_out"] += n
        sk.setdefault(sku_id, {"hours_out": 0, "cases": 0, "repeat_cases": 0})["hours_out"] += n
    for c in cases:
        rep = bool(c["repeats"])
        k = sk.setdefault(c["sku_id"], {"hours_out": 0, "cases": 0, "repeat_cases": 0})
        k["cases"] += 1
        k["repeat_cases"] += rep
        for sid in c["store_ids"]:
            s = st.setdefault(sid, {"hours_out": 0, "cases": 0, "repeat_cases": 0})
            s["cases"] += 1
            s["repeat_cases"] += rep
    rank = lambda d: (-d["hours_out"], -d["cases"], -d["repeat_cases"])  # noqa: E731
    fragile_stores = sorted(
        ({"store": stores[i][0], "area": stores[i][1], **v} for i, v in st.items()),
        key=lambda d: (*rank(d), d["store"]),
    )
    fragile_skus = sorted(
        ({"sku": skus[i][0], "name": skus[i][1], **v} for i, v in sk.items()),
        key=lambda d: (*rank(d), d["sku"]),
    )

    return {
        "run_id": run_id,
        "week_start": start.isoformat(),
        "week_end": end.isoformat(),
        "covered_until": until.isoformat(),
        "hours": round(_hours(start, until)),
        "partial": until < end,
        "run_ended": now >= run_end,
        "totals": {
            "cases_opened": len(cases),
            "cases_recovered": sum(
                1 for c in cases if c["recovered_at"] and c["recovered_at"] < until
            ),
            "cases_investigated": sum(1 for c in cases if c["finding_id"]),
            "repeat_cases": sum(1 for c in cases if c["repeats"]),
            "hours_out": sum(n for *_, n in out_hours),
            "stores_hit": len({s for s, _, _ in out_hours}),
            "skus_hit": len({k for _, k, _ in out_hours}),
        },
        "causes": causes,
        "fragile_stores": fragile_stores,
        "fragile_skus": fragile_skus,
        "contacts": contacts(conn, run_id, start, end),
        "platforms": by_platform(conn, run_id, cases, start, until),
        "contacts_by_platform": contacts_by_platform(conn, run_id, start, end),
    }


def _n(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word if n == 1 else plural or word + 's'}"


def markdown(body: dict) -> str:
    """A short plain-English summary, written only from the numbers in body."""
    ws = datetime.fromisoformat(body["week_start"]).astimezone(TZ)
    until = datetime.fromisoformat(body["covered_until"]).astimezone(TZ)
    t = body["totals"]
    span = f"{ws:%a %d %b %H:%M} to {until:%a %d %b %H:%M}"
    note = ""
    if body["partial"]:
        note = ", run ended mid-week" if body["run_ended"] else ", week still running"
    lines = [
        f"# Week of {ws:%a %d %b %Y}",
        "",
        f"Run {body['run_id']}, {span} ({_n(body['hours'], 'simulated hour')}{note}).",
        "",
    ]
    if t["cases_opened"] == 0 and t["hours_out"] == 0:
        lines.append("No stockout cases opened and no store ran out of any product this week.")
    else:
        lines.append(
            f"- {_n(t['cases_opened'], 'case')} opened, {t['cases_recovered']} recovered;"
            f" {_n(t['repeat_cases'], 'repeat')} of a cause seen on the same product in the"
            " previous 7 days."
        )
        lines.append(
            f"- {_n(t['hours_out'], 'hour')} out of stock (store x product) across"
            f" {_n(t['stores_hit'], 'store')} and {_n(t['skus_hit'], 'product')}."
        )

    if body["causes"]:
        lines += ["", "## Recurring causes", ""]
        for c in body["causes"]:
            line = f"- {c['label']}: {_n(c['cases'], 'case')} ({c['primary']} as the main cause)"
            if c["repeats"]:
                pairs = ", ".join(
                    f"case {p['case_id']} repeats case {p['earlier']}" for p in c["repeat_of"]
                )
                line += f", {_n(c['repeats'], 'repeat')} ({pairs})"
            top = c["skus"][0]
            if top["cases"] > 1:
                line += f". Most hit: {top['name']} ({top['sku']}), {_n(top['cases'], 'case')}"
            lines.append(line + ".")

    def fragile(title: str, rows: list[dict], name) -> None:
        rows = [r for r in rows if r["hours_out"] or r["cases"]][:TOP]
        if not rows:
            return
        lines.extend(["", f"## {title}", ""])
        for r in rows:
            line = f"- {name(r)}: {_n(r['hours_out'], 'hour')} out, {_n(r['cases'], 'case')}"
            if r["repeat_cases"]:
                line += f", {_n(r['repeat_cases'], 'repeat case')}"
            lines.append(line + ".")

    fragile("Fragile stores", body["fragile_stores"], lambda r: f"{r['area']} ({r['store']})")
    fragile("Fragile products", body["fragile_skus"], lambda r: f"{r['name']} ({r['sku']})")

    plats = body.get("platforms") or []
    if len(plats) > 1:  # which platform runs out more (one-platform runs read as before)
        lines += ["", "## Platforms", ""]
        for p in sorted(plats, key=lambda p: (-p["hours_out"], -p["cases_opened"], p["name"])):
            lines.append(
                f"- {p['name']}: {_n(p['cases_opened'], 'case')}"
                f" ({p['platform_responsible_cases']} with the platform responsible,"
                f" {_n(p['repeat_cases'], 'repeat')}), {_n(p['hours_out'], 'hour')} out of stock"
                f" across {_n(p['stores_hit'], 'store')}."
            )

    used = [c for c in body["contacts"] if c["requests"]]
    if len(plats) > 1:  # each platform's own account manager and support desk
        shared = [c for c in used if c["counterpart"] == "logistics"]
        used = [c for c in body.get("contacts_by_platform", []) if c["requests"]] + shared
    lines += ["", "## Contacts", ""]
    if not used:
        lines.append("No emails or tickets were sent this week.")
    for c in used:
        replies = _n(c["replies"], "reply", "replies")
        line = (
            f"- {c['label']}: {_n(c['requests'], 'request')}, {replies}"
            f" ({c['agreed']} agreed, {c['needs_more']} asked for more, {c['declined']} declined)"
        )
        if c["median_reply_hours"] is not None:
            line += f"; median reply in {c['median_reply_hours']:g} h"
        if c["median_hours_approval_to_recovery"] is not None:
            line += (
                f"; median {c['median_hours_approval_to_recovery']:g} h from approval to recovery"
                f" ({_n(c['recoveries_linked'], 'request')} linked)"
            )
        lines.append(line + ".")
    return "\n".join(lines) + "\n"


class Learner:
    """Writes the weekly insights reports for one run."""

    def __init__(self, conn: psycopg.Connection, run_id: int):
        self.conn, self.run_id = conn, run_id
        self.start, self.end = conn.execute(
            "select starts_at, starts_at + make_interval(hours => hours) from sim_runs"
            " where id = %s",
            (run_id,),
        ).fetchone()
        self.written = {
            r[0]
            for r in conn.execute(
                "select week_start from insights_reports where run_id = %s", (run_id,)
            )
        }

    def weeks(self, until: datetime) -> list[datetime]:
        """Start of every week the run has reached by `until`."""
        out, ws = [], week_start(self.start)
        while ws < min(until, self.end):
            out.append(ws)
            ws += WEEK
        return out

    def tick(self, now: datetime) -> list[int]:
        """Write each week that has ended, and the last (partial) week once the run is over.
        Returns the new report ids."""
        over = now >= self.end
        return [
            self.write(ws, now)
            for ws in self.weeks(now)
            if ws not in self.written and (ws + WEEK <= now or over)
        ]

    def rebuild(self, now: datetime) -> list[int]:
        """(Re)write every week up to now, the current one included."""
        return [self.write(ws, now) for ws in self.weeks(now)]

    def write(self, ws: datetime, now: datetime) -> int:
        body = build(self.conn, self.run_id, ws, now)
        rid = self.conn.execute(
            """
            insert into insights_reports (run_id, week_start, body, markdown)
            values (%s, %s, %s, %s)
            on conflict (run_id, week_start) do update
              set body = excluded.body, markdown = excluded.markdown, created_at = now()
            returning id
            """,
            (self.run_id, ws, Jsonb(body), markdown(body)),
        ).fetchone()[0]
        self.written.add(ws)
        return rid


def reports(conn: psycopg.Connection, run_id: int, now: datetime) -> list[dict]:
    """Stored weekly reports, oldest first, plus the current week built on the fly (not stored)
    while the run is still going and that week has no report yet."""
    rows = _rows(
        conn,
        "select id, week_start, created_at, body, markdown from insights_reports"
        " where run_id = %s order by week_start",
        (run_id,),
    )
    for r in rows:
        r["stored"] = True
    learner = Learner(conn, run_id)
    have = {r["week_start"] for r in rows}
    for ws in learner.weeks(now):
        if ws not in have:
            body = build(conn, run_id, ws, now)
            rows.append(
                {"id": None, "week_start": ws, "created_at": None, "body": body,
                 "markdown": markdown(body), "stored": False}
            )  # fmt: skip
    rows.sort(key=lambda r: r["week_start"])
    return rows
