"""Streaming bid/ask first passage labels. Labels are outcomes, never entry features."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Outcome:
    index: int
    side: int
    distance: int
    horizon: int
    available_at: int
    result: str
    elapsed: int


def label(bars, index, side, distance, horizon, fee, slip, swap_buy=0, swap_sell=0):
    if side not in (-1, 1) or distance <= 0 or horizon <= 0 or min(fee, slip) < 0:
        raise ValueError("invalid label parameters")
    start, _, op, _, _, _, spread = bars[index]
    entry = op + (spread if side == 1 else 0) + side * slip
    prev = start
    previous_day = bars[index][1] // 1440
    swap = 0
    for j in range(index, len(bars)):
        t, local, o, h, l, c, s = bars[j]
        for day in range(previous_day, local // 1440):
            weekday = (day + 3) % 7
            if weekday < 5:
                swap += (swap_buy if side == 1 else swap_sell) * (
                    3 if weekday == 2 else 1
                )
        previous_day = local // 1440
        if j > index and prev + 1 >= start + horizon:
            return Outcome(
                index, side, distance, horizon, start + horizon, "timeout", horizon
            )
        if j > index and t != prev + 1:
            return Outcome(index, side, distance, horizon, t, "missing", t - start)
        if t >= start + horizon:
            return Outcome(
                index, side, distance, horizon, start + horizon, "timeout", horizon
            )
        prev = t
        ask = s if side == -1 else 0
        opening = side * (o + ask - entry) - fee - slip - swap
        worst = side * ((l if side == 1 else h) + ask - entry) - fee - slip - swap
        best = side * ((h if side == 1 else l) + ask - entry) - fee - slip - swap
        if opening <= -distance:
            result = "loss"
        elif opening >= distance:
            result = "win"
        elif worst <= -distance:
            result = "ambiguous" if best >= distance else "loss"
        elif best >= distance:
            result = "win"
        else:
            continue
        # All intrabar outcomes become observable only after that minute ends.
        return Outcome(index, side, distance, horizon, t + 1, result, t - start)
    return Outcome(
        index,
        side,
        distance,
        horizon,
        prev + 1,
        "timeout" if prev + 1 >= start + horizon else "censored",
        prev - start + 1,
    )


def purged(outcomes, cutoff):
    """Only labels fully observable before the next period starts may train."""
    return (
        row
        for row in outcomes
        if row.available_at < cutoff and row.result in ("win", "loss")
    )
