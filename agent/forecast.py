"""The brand's demand forecast: hourly, per store and SKU, refit once a day with statsforecast.

Demand = units sold + orders cancelled. Hours when the product was unavailable show zero sales
only because nothing could be bought, so they are filled from the same hour a day earlier
before fitting.
"""

from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import psycopg
from statsforecast import StatsForecast
from statsforecast.models import SeasonalWindowAverage

HISTORY_DAYS = 7
HORIZON_HOURS = 48
MIN_HISTORY_HOURS = 24
SEASON = 24


def demand_history(
    conn: psycopg.Connection, run_id: int, now: datetime
) -> tuple[list[tuple[int, int]], np.ndarray]:
    """Hourly demand per (store_id, sku_id) before `now`, censored hours filled: (series, T)."""
    rows = conn.execute(
        """
        select store_id, sku_id, units_sold + units_cancelled, available
        from store_hourly
        where run_id = %s and ts >= %s and ts < %s
        order by store_id, sku_id, ts
        """,
        (run_id, now - timedelta(days=HISTORY_DAYS), now),
    ).fetchall()
    if not rows:
        return [], np.zeros((0, 0))
    df = pd.DataFrame(rows, columns=["store_id", "sku_id", "y", "available"])
    keys = list(df.groupby(["store_id", "sku_id"], sort=False).size().index)
    n = len(keys)
    y = df["y"].to_numpy(dtype=float).reshape(n, -1)
    ok = df["available"].to_numpy(dtype=bool).reshape(n, -1)
    return keys, _fill_censored(y, ok)


def _fill_censored(y: np.ndarray, ok: np.ndarray) -> np.ndarray:
    y = y.copy()
    seen = np.where(ok, y, np.nan)
    mean = np.nan_to_num(np.nanmean(seen, axis=1), nan=0.0) if ok.any() else np.zeros(len(y))
    for t in range(y.shape[1]):
        bad = ~ok[:, t]
        if bad.any():
            y[bad, t] = y[bad, t - SEASON] if t >= SEASON else mean[bad]
    return y


def refit(conn: psycopg.Connection, run_id: int, now: datetime) -> int:
    """Fit on the last week, store a 48-hour forecast made at `now`. Returns rows written.

    Top-down: statsforecast forecasts each SKU's city-wide hourly demand on each platform (far
    less noisy than a single store; each platform has its own customers), then each store gets
    its share of that total's recent demand.
    """
    keys, y = demand_history(conn, run_id, now)
    if y.shape[1] < MIN_HISTORY_HOURS:
        return 0
    # Platforms in store order (the run's first platform is 0), so a one-platform run groups
    # exactly by SKU as before.
    plat_rank: dict[str, int] = {}
    plat_of = {}
    for store_id, code in conn.execute(
        "select id, platform from stores where run_id = %s order by id", (run_id,)
    ):
        plat_of[store_id] = plat_rank.setdefault(code, len(plat_rank))
    groups = sorted({(plat_of[store], sku) for store, sku in keys})
    group_row = {g: i for i, g in enumerate(groups)}
    rows_of = np.array([group_row[(plat_of[store], sku)] for store, sku in keys])
    city = np.zeros((len(groups), y.shape[1]))
    np.add.at(city, rows_of, y)

    n, t = city.shape
    window = max(1, min(HISTORY_DAYS, t // SEASON))
    df = pd.DataFrame(
        {"unique_id": np.repeat(np.arange(n), t), "ds": np.tile(np.arange(t), n), "y": city.ravel()}
    )
    model = SeasonalWindowAverage(season_length=SEASON, window_size=window)
    out = StatsForecast(models=[model], freq=1).forecast(df=df, h=HORIZON_HOURS)
    out = out.sort_values(["unique_id", "ds"])
    city_fc = out[model.alias].to_numpy().clip(min=0).reshape(n, HORIZON_HOURS)

    stores_per_sku = np.bincount(rows_of, minlength=n)
    share = (y.sum(axis=1) + 1) / (city.sum(axis=1)[rows_of] + stores_per_sku[rows_of])
    units = city_fc[rows_of] * share[:, None]

    with (
        conn.cursor() as cur,
        cur.copy("copy forecasts (run_id, store_id, sku_id, made_at, ts, units) from stdin") as cp,
    ):
        for i, (store_id, sku_id) in enumerate(keys):
            for h in range(HORIZON_HOURS):
                cp.write_row(
                    (run_id, store_id, sku_id, now, now + timedelta(hours=h), float(units[i, h]))
                )
    return len(keys) * HORIZON_HOURS
