"""Completed-bar features and explicit costs, separate from trade construction."""

import sys, csv, io, zipfile, calendar
from pathlib import Path
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "forex_longterm"))
from market import load
from fxpro_audit import EXPECTED

TIMEFRAMES = (1, 5, 10, 15, 30, 60, 120, 240, 1440)
HORIZONS = (1, 5, 10, 15, 30, 60, 120, 240, 480, 720, 1440, 2880)
LEVELS = (20, 30, 40, 50, 75, 100, 150, 200, 300, 400, 500, "0.5ATR", "1ATR", "2ATR")
FAMILIES = {
    "hour": 24,
    "weekday": 7,
    "month_position": 3,
    "quarter_end": 2,
    "momentum": 5,
    "deviation": 5,
    "volatility": 3,
    "spread": 3,
    "fixing": 3,
    "open_session": 4,
    "acceleration": 3,
    "streak": 3,
    "activity": 3,
}


def arrays(path):
    b, passport = load(path, "Europe/Helsinki", "FxPro")
    if passport["sha256"] != EXPECTED or len(b) != 999505:
        raise ValueError("archive")
    a = np.frombuffer(b.a, dtype=np.int32).reshape(-1, 7)
    result = {
        name: a[:, i].copy()
        for i, name in enumerate(
            ("utc", "server", "open", "high", "low", "close", "spread")
        )
    }
    result["ticks"] = np.empty(len(b), dtype=np.int32)
    with zipfile.ZipFile(path) as archive:
        with archive.open(archive.namelist()[0]) as raw:
            for i, row in enumerate(
                csv.DictReader(
                    io.TextIOWrapper(raw, encoding="utf-8-sig"), delimiter="\t"
                )
            ):
                result["ticks"][i] = int(row["<TICKVOL>"])
    if i + 1 != len(b):
        raise ValueError("tick count")
    result["last_bar_closed"] = False
    passport["last_bar_completeness"] = (
        "unconfirmed; its high/low excluded from future paths"
    )
    return result, passport


def previous_mean(a, n=20):
    prefix = np.r_[0, np.cumsum(a, dtype=np.float64)]
    result = np.full(len(a), np.nan)
    if len(a) > n:
        result[n:] = (prefix[n:-1] - prefix[: -n - 1]) / n
    return result


def contiguous_end(t):
    ends = np.r_[np.flatnonzero(np.diff(t) != 1) + 1, len(t)]
    starts = np.r_[0, ends[:-1]]
    return np.repeat(ends, ends - starts).astype("u4")


def frames(a, tf):
    bucket = a["server"] // tf
    starts = np.r_[0, np.flatnonzero(np.diff(bucket)) + 1]
    ends = np.r_[starts[1:], len(bucket)]
    last = ends - 1
    valid = (
        (ends - starts == tf)
        & (a["server"][starts] % tf == 0)
        & (a["utc"][last] - a["utc"][starts] == tf - 1)
    )
    exists = ends < len(bucket)
    valid &= exists
    safe = np.minimum(ends, len(bucket) - 1)
    valid &= a["utc"][safe] - a["utc"][last] == 1
    all_high = np.maximum.reduceat(a["high"], starts)
    all_low = np.minimum.reduceat(a["low"], starts)
    all_ticks = np.add.reduceat(a["ticks"].astype("i8"), starts)
    index = ends[valid].astype("u4")
    bar_last = last[valid]
    if not len(index):
        return dict(
            indices=index,
            atr=np.array([], dtype="f8"),
            categories={name: np.array([], dtype="i2") for name in FAMILIES},
        )
    close = a["close"][bar_last].astype("f8")
    tr = (all_high[valid] - all_low[valid]).astype("f8")
    tick = all_ticks[valid]
    del bucket, starts, ends, last, valid, exists, safe, all_high, all_low, all_ticks
    atr = previous_mean(tr)
    denom = np.where(atr > 0, atr, np.nan)
    r = close - np.r_[np.nan, close[:-1]]
    categories = {}

    def category(name, value, edges):
        categories[name] = np.where(
            np.isfinite(value), np.digitize(value, edges), -1
        ).astype("i2")

    category("momentum", r / denom, [-1, -0.25, 0.25, 1])
    centered = close - close[0]
    mean = previous_mean(centered)
    variance = np.maximum(0, previous_mean(centered * centered) - mean * mean)
    sd = np.sqrt(variance)
    sd[sd == 0] = np.nan
    category("deviation", (centered - mean) / sd, [-2, -1, 1, 2])
    del close, centered, mean, variance, sd
    category("volatility", tr / denom, [0.75, 1.5])
    category("acceleration", (r - np.r_[np.nan, r[:-1]]) / denom, [-0.25, 0.25])
    direction = np.sign(r)
    streak = np.where(
        (direction == np.r_[0, direction[:-1]])
        & (direction == np.r_[np.zeros(min(2, len(direction))), direction[:-2]]),
        direction,
        0,
    )
    categories["streak"] = (streak + 1).astype("i2")
    category("activity", tick / previous_mean(tick), [0.75, 1.5])
    del r, tr, denom, direction, streak, tick
    local = a["server"][index]
    day = local // 1440
    dates = a["utc"][index] // 1440
    unique, inverse = np.unique(dates, return_inverse=True)
    london = np.array(
        [
            datetime.fromtimestamp(int(d) * 86400 + 43200, timezone.utc)
            .astimezone(ZoneInfo("Europe/London"))
            .utcoffset()
            .total_seconds()
            / 60
            for d in unique
        ],
        dtype="i2",
    )[inverse]
    newyork = np.array(
        [
            datetime.fromtimestamp(int(d) * 86400 + 43200, timezone.utc)
            .astimezone(ZoneInfo("America/New_York"))
            .utcoffset()
            .total_seconds()
            / 60
            for d in unique
        ],
        dtype="i2",
    )[inverse]
    lon = (a["utc"][index] + london) % 1440
    ny = (a["utc"][index] + newyork) % 1440
    uday, di = np.unique(day, return_inverse=True)
    dom = np.array(
        [datetime.fromtimestamp(int(d) * 86400, timezone.utc).day for d in uday],
        dtype="i2",
    )[di]
    endmonth = np.array(
        [
            calendar.monthrange(
                datetime.fromtimestamp(int(d) * 86400, timezone.utc).year,
                datetime.fromtimestamp(int(d) * 86400, timezone.utc).month,
            )[1]
            for d in uday
        ],
        dtype="i2",
    )[di]
    month = np.array(
        [datetime.fromtimestamp(int(d) * 86400, timezone.utc).month for d in uday],
        dtype="i2",
    )[di]
    categories.update(
        hour=(local % 1440 // 60).astype("i2"),
        weekday=((day + 3) % 7).astype("i2"),
        month_position=np.where(dom <= 3, 0, np.where(dom > endmonth - 3, 2, 1)).astype(
            "i2"
        ),
        quarter_end=((month % 3 == 0) & (dom > endmonth - 3)).astype("i2"),
        spread=np.digitize(a["spread"][bar_last], [15, 21]).astype("i2"),
        fixing=np.where(
            (lon >= 15 * 60 + 30) & (lon < 16 * 60),
            0,
            np.where((lon >= 16 * 60) & (lon < 16 * 60 + 30), 1, 2),
        ).astype("i2"),
        open_session=np.where(
            (lon >= 480) & (lon < 540),
            0,
            np.where(
                (ny >= 480) & (ny < 540), 1, np.where((lon >= 780) & (lon < 960), 2, 3)
            ),
        ).astype("i2"),
    )
    for name in ("fixing", "open_session"):
        categories[name] = np.where((dates + 3) % 7 < 5, categories[name], -1).astype(
            "i2"
        )
    return dict(indices=index, atr=atr, categories=categories)


def cumulative_swap(server, rate):
    day = server // 1440
    first = int(day[0])
    last = int(day[-1])
    d = np.arange(first, last + 1)
    w = (d + 3) % 7
    charge = rate * np.where(w < 5, np.where(w == 2, 3, 1), 0)
    cumulative = np.r_[0, np.cumsum(charge, dtype="i8")]
    return cumulative[day - first]


def quotes(a, indices, side, fee=8, slip=2, swap_buy=5, swap_sell=5, compact=False):
    rate = swap_buy if side == 1 else swap_sell
    swap = cumulative_swap(a["server"], rate)
    if side == 1:
        high = a["high"].astype("i8") - swap
        low = a["low"].astype("i8") - swap
        op = a["open"].astype("i8") - swap
        entry = (
            a["open"][indices].astype("i8")
            + a["spread"][indices]
            + fee
            + 2 * slip
            - swap[indices]
        )
    else:
        high = -a["low"].astype("i8") - a["spread"] - swap
        low = -a["high"].astype("i8") - a["spread"] - swap
        op = -a["open"].astype("i8") - a["spread"] - swap
        entry = -a["open"][indices].astype("i8") + fee + 2 * slip - swap[indices]
    values = (high, low, op, entry)
    if compact:
        if any(
            value.min() < np.iinfo("i4").min or value.max() > np.iinfo("i4").max
            for value in values
        ):
            raise ValueError("compact quote range")
        return tuple(value.astype("i4") for value in values)
    return values
