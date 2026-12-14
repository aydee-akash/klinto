"""Monitor agent: spots stockouts and likely stockouts, and groups them into cases.

Runs once per simulated hour and reads only the world's public tables, never `truth`.

- unavailable:       the app does not offer the product in a store (out, delisted, not serviceable)
- orders_cancelled:  the app offers it but orders get cancelled (stock that is not really there)
- predicted:         the store is projected to run out within HORIZON_HOURS

The projection starts from the store's stock, takes the forecast scaled by how far the city's
demand for the SKU is running above or below forecast right now, and adds the trucks already
on the way plus the refills the platform's visible reorder rules will trigger.

A case is about one SKU on one platform: Masala chips out at SwiftCart and at Minuto are two
cases. Each platform's projection uses its own hub, refill hours and truck lead time, and its own
demand-against-forecast ratio (each platform has its own customers).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np
import psycopg
from psycopg.types.json import Jsonb

from agent import forecast
from agent.platforms import run_platforms
from sim.config import TZ

ACTOR = "monitor"
HORIZON_HOURS = 6
RATIO_HOURS = 2
RATIO_CLIP = (0.7, 6.0)
RECOVERY_HOURS = 3
REOPEN_WITHIN_HOURS = 24  # a SKU that relapses this soon reopens its last case
ACTIVE = ("open", "investigating", "awaiting_approval", "resolving")
SEVERE = ("unavailable", "orders_cancelled")


@dataclass
class TickResult:
    now: datetime
    new_alerts: list[int] = field(default_factory=list)
    opened: list[int] = field(default_factory=list)
    recovered: list[int] = field(default_factory=list)
    reopened: list[int] = field(default_factory=list)


@dataclass
class StoreState:
    """Latest reported hour, arrays shaped (stores, skus)."""

    stock: np.ndarray
    available: np.ndarray
    cancelled: np.ndarray
    row_id: np.ndarray


class Monitor:
    def __init__(self, conn: psycopg.Connection, run_id: int):
        self.conn, self.run_id = conn, run_id
        self.starts_at = conn.execute(
            "select starts_at from sim_runs where id = %s", (run_id,)
        ).fetchone()[0]
        self.store_ids = [
            r[0]
            for r in conn.execute("select id from stores where run_id = %s order by id", (run_id,))
        ]
        self.sku_ids = [
            r[0]
            for r in conn.execute("select id from skus where run_id = %s order by id", (run_id,))
        ]
        self.s_pos = {sid: i for i, sid in enumerate(self.store_ids)}
        self.k_pos = {kid: i for i, kid in enumerate(self.sku_ids)}
        self.platforms = run_platforms(conn, run_id)
        first = next(iter(self.platforms.values()))
        self.hub_id, self.city = first.hub_id, first.city
        plat_of = {sid: code for code, p in self.platforms.items() for sid in p.store_ids}
        self.s_plat = [plat_of.get(sid, first.code) for sid in self.store_ids]
        # Store rows of each platform (all rows, as a plain slice, when there is one platform).
        self.groups: list[tuple[str, slice | np.ndarray]] = (
            [(first.code, slice(None))]
            if len(self.platforms) == 1
            else [
                (code, np.array([i for i, c in enumerate(self.s_plat) if c == code], dtype=int))
                for code in self.platforms
            ]
        )

    # ------------------------------------------------------------------ tick

    def now(self) -> datetime:
        return self.conn.execute(
            "select sim_now from sim_runs where id = %s", (self.run_id,)
        ).fetchone()[0]

    def tick(self) -> TickResult:
        now = self.now()
        result = TickResult(now)
        if now <= self.starts_at:
            return result
        self._refit_if_due(now)

        state = self._state(now)
        out_in = self._predict(now, state)
        kinds = np.full(state.stock.shape, "", dtype=object)
        kinds[out_in >= 0] = "predicted"
        kinds[state.cancelled > 0] = "orders_cancelled"
        kinds[~state.available] = "unavailable"

        cases = self._active_cases()  # (platform, sku_id) -> (case_id, {store_id: {kinds}})
        for s, k in zip(*np.nonzero(kinds != ""), strict=True):
            kind, store_id, sku_id = kinds[s, k], self.store_ids[s], self.sku_ids[k]
            key = (self.s_plat[s], sku_id)
            case_id, seen = cases.get(key, (None, {}))
            have = seen.get(store_id, set())
            if kind in have or (kind == "predicted" and have & set(SEVERE)):
                continue
            if case_id is None:
                case_id, seen = self._reopen_case(sku_id, now, key[0])
                if case_id is None:
                    case_id = self._open_case(sku_id, now, key[0])
                    result.opened.append(case_id)
                else:
                    result.reopened.append(case_id)
                    have = seen.get(store_id, set())
                cases[key] = (case_id, seen)
                if kind in have or (kind == "predicted" and have & set(SEVERE)):
                    continue
            predicted_at = now + timedelta(hours=int(out_in[s, k])) if kind == "predicted" else None
            result.new_alerts.append(
                self._alert(case_id, store_id, sku_id, now, kind, state, s, k, predicted_at)
            )
            seen.setdefault(store_id, set()).add(kind)

        result.recovered = self._recover(now, cases, kinds)
        self.conn.commit()
        return result

    # ----------------------------------------------------------------- state

    def _refit_if_due(self, now: datetime) -> None:
        hours_in = int((now - self.starts_at).total_seconds() // 3600)
        if hours_in < forecast.MIN_HISTORY_HOURS:
            return
        latest = self._latest_forecast_at(now)
        if latest is not None and now.astimezone(TZ).hour != 0:
            return
        if latest == now:
            return
        rows = forecast.refit(self.conn, self.run_id, now)
        self._log(now, "forecast_refit", None, {"rows": rows, "model": "SeasonalWindowAverage"})

    def _latest_forecast_at(self, now: datetime) -> datetime | None:
        return self.conn.execute(
            "select max(made_at) from forecasts where run_id = %s and made_at <= %s",
            (self.run_id, now),
        ).fetchone()[0]

    def _state(self, now: datetime) -> StoreState:
        shape = (len(self.store_ids), len(self.sku_ids))
        st = StoreState(
            np.zeros(shape, dtype=np.int64),
            np.ones(shape, dtype=bool),
            np.zeros(shape, dtype=np.int64),
            np.zeros(shape, dtype=np.int64),
        )
        rows = self.conn.execute(
            "select id, store_id, sku_id, stock_units, available, units_cancelled"
            " from store_hourly where run_id = %s and ts = %s",
            (self.run_id, now - timedelta(hours=1)),
        ).fetchall()
        for row_id, store_id, sku_id, stock, available, cancelled in rows:
            i, j = self.s_pos[store_id], self.k_pos[sku_id]
            st.row_id[i, j], st.stock[i, j] = row_id, stock
            st.available[i, j], st.cancelled[i, j] = available, cancelled
        return st

    def _forecast(self, start: datetime, hours: int) -> np.ndarray | None:
        """Latest forecast for hours [start, start + hours), shape (stores, skus, hours)."""
        rows = self.conn.execute(
            """
            select distinct on (store_id, sku_id, ts) store_id, sku_id, ts, units
            from forecasts
            where run_id = %s and ts >= %s and ts < %s and made_at <= %s
            order by store_id, sku_id, ts, made_at desc
            """,
            (self.run_id, start, start + timedelta(hours=hours), max(start, self.now())),
        ).fetchall()
        if not rows:
            return None
        f = np.zeros((len(self.store_ids), len(self.sku_ids), hours))
        for store_id, sku_id, ts, units in rows:
            h = int((ts - start).total_seconds() // 3600)
            f[self.s_pos[store_id], self.k_pos[sku_id], h] = units
        return f

    def _demand_ratio(self, now: datetime) -> dict[str, np.ndarray]:
        """Per platform and SKU: recent city demand / forecast, over stores that were available."""
        ratio = {code: np.ones(len(self.sku_ids)) for code, _ in self.groups}
        start = now - timedelta(hours=RATIO_HOURS)
        f = self._forecast(start, RATIO_HOURS)
        if f is None:
            return ratio
        actual = np.zeros_like(f)
        ok = np.zeros(f.shape, dtype=bool)
        rows = self.conn.execute(
            "select store_id, sku_id, ts, units_sold + units_cancelled, available"
            " from store_hourly where run_id = %s and ts >= %s and ts < %s",
            (self.run_id, start, now),
        ).fetchall()
        for store_id, sku_id, ts, y, available in rows:
            h = int((ts - start).total_seconds() // 3600)
            i, j = self.s_pos[store_id], self.k_pos[sku_id]
            actual[i, j, h], ok[i, j, h] = y, available
        for code, ix in self.groups:
            a = np.where(ok[ix], actual[ix], 0).sum(axis=(0, 2))
            e = np.where(ok[ix], f[ix], 0).sum(axis=(0, 2))
            ratio[code] = np.clip((a + 2) / (e + 2), *RATIO_CLIP)
        return ratio

    def _platform_rules(self, now: datetime):
        """Reorder levels in force, each platform's refill hours, truck lead time and hub stock,
        and trucks en route."""
        S, K = len(self.store_ids), len(self.sku_ids)
        rop, target = np.zeros((S, K)), np.zeros((S, K))
        for store_id, sku_id, r, t in self.conn.execute(
            """
            select distinct on (store_id, sku_id) store_id, sku_id, reorder_level, target_level
            from reorder_levels where run_id = %s and ts <= %s
            order by store_id, sku_id, ts desc
            """,
            (self.run_id, now),
        ):
            rop[self.s_pos[store_id], self.k_pos[sku_id]] = r
            target[self.s_pos[store_id], self.k_pos[sku_id]] = t

        cycle_hours: dict[str, set[int]] = {}
        lead: dict[str, int] = {}
        hub: dict[str, np.ndarray] = {}
        for code, _ in self.groups:
            hub_id = self.platforms[code].hub_id
            recent = self.conn.execute(
                "select distinct extract(hour from dispatched_at at time zone 'Asia/Kolkata')::int,"
                " extract(epoch from arrives_at - dispatched_at)::int / 3600"
                " from platform_transfers where run_id = %s and dispatched_at >= %s"
                " and warehouse_id = %s",
                (self.run_id, now - timedelta(hours=48), hub_id),
            ).fetchall()
            cycle_hours[code] = {h for h, _ in recent}
            lead[code] = max((lead for _, lead in recent), default=2)
            hub[code] = np.zeros(K)
            for sku_id, units in self.conn.execute(
                "select sku_id, stock_units from warehouse_hourly"
                " where warehouse_id = %s and ts = %s",
                (hub_id, now - timedelta(hours=1)),
            ):
                hub[code][self.k_pos[sku_id]] = units

        en_route = defaultdict(lambda: np.zeros((S, K)))
        for store_id, sku_id, arrives_at, qty in self.conn.execute(
            "select store_id, sku_id, arrives_at, sent_qty from platform_transfers"
            " where run_id = %s and arrives_at >= %s and sent_qty > 0",
            (self.run_id, now),
        ):
            h = int((arrives_at - now).total_seconds() // 3600)
            en_route[h][self.s_pos[store_id], self.k_pos[sku_id]] += qty
        return rop, target, cycle_hours, lead, hub, en_route

    def _predict(self, now: datetime, st: StoreState) -> np.ndarray:
        """Hours from now until each store runs out (-1 = not within the horizon)."""
        out_in = np.full(st.stock.shape, -1)
        f = self._forecast(now, HORIZON_HOURS)
        if f is None:
            return out_in
        ratios = self._demand_ratio(now)
        rop_all, target_all, cycle_hours, leads, hubs, arrivals_all = self._platform_rules(now)
        for code, ix in self.groups:  # each platform's stores share its hub and its trucks
            ratio, lead, hub, hours = ratios[code], leads[code], hubs[code], cycle_hours[code]
            rop, target = rop_all[ix], target_all[ix]
            shape = rop.shape
            arrivals = defaultdict(lambda shape=shape: np.zeros(shape))
            for h, a in arrivals_all.items():
                arrivals[h] = a[ix]
            pending = sum(arrivals.values(), np.zeros(rop.shape))
            out, fp = out_in[ix], f[ix]

            proj = st.stock[ix].astype(float)
            watch = st.available[ix] & (st.cancelled[ix] == 0)
            for h in range(HORIZON_HOURS):
                if h in arrivals:
                    proj += arrivals[h]
                    pending -= arrivals[h]
                if (now + timedelta(hours=h)).astimezone(TZ).hour in hours:
                    need = np.where(proj <= rop, target - proj - pending, 0).clip(min=0)
                    total = need.sum(axis=0)
                    share = np.divide(hub, total, out=np.ones_like(hub), where=total > 0).clip(
                        max=1
                    )
                    send = need * share
                    hub -= send.sum(axis=0)
                    if h + lead < HORIZON_HOURS:
                        arrivals[h + lead] = arrivals[h + lead] + send
                    pending += send
                proj -= fp[:, :, h] * ratio
                newly = watch & (proj < 0.5) & (out < 0)
                out[newly] = h
            out_in[ix] = out
        return out_in

    # ----------------------------------------------------------------- cases

    def _active_cases(self) -> dict[tuple[str, int], tuple[int, dict[int, set[str]]]]:
        cases: dict[tuple[str, int], tuple[int, dict[int, set[str]]]] = {}
        rows = self.conn.execute(
            """
            select c.id, c.platform, c.sku_id, a.store_id, a.kind
            from cases c left join alerts a on a.case_id = c.id
            where c.run_id = %s and c.status = any(%s)
            """,
            (self.run_id, list(ACTIVE)),
        ).fetchall()
        for case_id, platform, sku_id, store_id, kind in rows:
            _, seen = cases.setdefault((platform, sku_id), (case_id, {}))
            if store_id is not None:
                seen.setdefault(store_id, set()).add(kind)
        return cases

    def _open_case(self, sku_id: int, now: datetime, platform: str | None = None) -> int:
        p = self.platforms.get(platform) or next(iter(self.platforms.values()))
        case_id = self.conn.execute(
            "insert into cases (run_id, sku_id, city, opened_at, updated_at, platform)"
            " values (%s, %s, %s, %s, %s, %s) returning id",
            (self.run_id, sku_id, p.city, now, now, p.code),
        ).fetchone()[0]
        details = {"sku_id": sku_id}
        if len(self.platforms) > 1:
            details["platform"] = p.code
        self._log(now, "case_opened", case_id, details)
        return case_id

    def _reopen_case(
        self, sku_id: int, now: datetime, platform: str | None = None
    ) -> tuple[int | None, dict]:
        platform = platform or next(iter(self.platforms))
        row = self.conn.execute(
            """
            select id from cases
            where run_id = %s and sku_id = %s and platform = %s and status = 'recovered'
              and recovered_at >= %s
            order by recovered_at desc limit 1
            """,
            (self.run_id, sku_id, platform, now - timedelta(hours=REOPEN_WITHIN_HOURS)),
        ).fetchone()
        if row is None:
            return None, {}
        case_id = row[0]
        self.conn.execute(
            "update cases set status = 'open', recovered_at = null, updated_at = %s where id = %s",
            (now, case_id),
        )
        self._log(now, "case_reopened", case_id, {})
        seen: dict[int, set[str]] = {}
        for store_id, kind in self.conn.execute(
            "select store_id, kind from alerts where case_id = %s", (case_id,)
        ):
            seen.setdefault(store_id, set()).add(kind)
        return case_id, seen

    def _alert(self, case_id, store_id, sku_id, now, kind, st, s, k, predicted_at) -> int:
        alert_id = self.conn.execute(
            """
            insert into alerts (run_id, case_id, store_id, sku_id, ts, kind, stock_units,
                                predicted_out_at, source_table, source_row_id)
            values (%s, %s, %s, %s, %s, %s, %s, %s, 'store_hourly', %s) returning id
            """,
            (self.run_id, case_id, store_id, sku_id, now, kind, int(st.stock[s, k]),
             predicted_at, int(st.row_id[s, k])),
        ).fetchone()[0]  # fmt: skip
        self.conn.execute("update cases set updated_at = %s where id = %s", (now, case_id))
        details = {"alert_id": alert_id, "store_id": store_id, "kind": kind}
        if predicted_at:
            details["predicted_out_at"] = predicted_at.isoformat()
        self._log(now, "alert_raised", case_id, details)
        return alert_id

    def _recover(self, now: datetime, cases, kinds: np.ndarray) -> list[int]:
        """Close cases whose stores have been fine for RECOVERY_HOURS and are not at risk."""
        recovered = []
        since = now - timedelta(hours=RECOVERY_HOURS)
        for (_platform, sku_id), (case_id, seen) in cases.items():
            if not seen:
                continue
            k = self.k_pos[sku_id]
            if any(kinds[self.s_pos[sid], k] for sid in seen):
                continue
            opened_at = self.conn.execute(
                "select opened_at from cases where id = %s", (case_id,)
            ).fetchone()[0]
            if opened_at > since:
                continue
            bad = self.conn.execute(
                """
                select count(*) from store_hourly
                where sku_id = %s and store_id = any(%s) and ts >= %s and ts < %s
                  and (not available or units_cancelled > 0)
                """,
                (sku_id, list(seen), since, now),
            ).fetchone()[0]
            if bad:
                continue
            self.conn.execute(
                "update cases set status = 'recovered', recovered_at = %s, updated_at = %s"
                " where id = %s",
                (now, now, case_id),
            )
            self._log(now, "case_recovered", case_id, {"stores": len(seen)})
            recovered.append(case_id)
        return recovered

    def _log(self, now: datetime, action: str, case_id: int | None, details: dict) -> None:
        self.conn.execute(
            "insert into audit_log (run_id, sim_ts, actor, action, case_id, details)"
            " values (%s, %s, %s, %s, %s, %s)",
            (self.run_id, now, ACTOR, action, case_id, Jsonb(details)),
        )
