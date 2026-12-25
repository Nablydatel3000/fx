"""Private, read-only M1 control audit. Never starts the research queue."""

import csv
import json
from zoneinfo import ZoneInfo
from collections import Counter
from itertools import zip_longest
from pathlib import Path
from market import Config, digest, load, signals, stamp
from engines import Trade, fast
from research import BASE, compare

EXPECTED = "0871ee9decd05917ec1abca7bf7e592995d5fb180944f1f0221425b5aaab711c"


def control_events(b):
    # Independent of the aggregation deque and signal feature functions.
    continuous = 0
    prev = None
    for i, (utc, local, *_) in enumerate(b):
        continuous = continuous + 1 if prev == (utc - 1, local - 1) else 0
        prev = (utc, local)
        if continuous < 630 or local % 30 or not 14 <= local // 60 % 24 < 18:
            continue
        close = b[i - 1][5]
        delta = close - b[i - 601][5]
        prior = b[i - 31][5]
        if delta > 100 and close < prior:
            yield i, 1
        elif delta < -100 and close > prior:
            yield i, -1


def check_control(b, folder):
    p = Config()
    sides = Counter()
    with (folder / "signals.csv").open("x") as out:
        writer = csv.writer(out)
        writer.writerow(["entry_server", "utc_minute", "side"])
        for actual, manual in zip_longest(signals(b, p, 0, len(b)), control_events(b)):
            if actual != manual:
                raise ValueError(("signal mismatch", actual, manual))
            i, d = actual
            sides[d] += 1
            writer.writerow([stamp(b[i][1]).strftime("%F %R"), b[i][0], d])
    with (folder / "ledger.csv").open("x") as out:
        writer = csv.writer(out)
        writer.writerow(Trade._fields)
        count = compare(b, p, 0, len(b), writer)
    exits = Counter()
    uncertain = []
    flags = 0
    net = 0
    day = None
    j = 0
    for trade in fast(b, control_events(b), p, BASE):
        while b[j][0] < trade.start:
            j += 1
        m = b[j][1]
        if (
            day == m // 1440
            or trade.end < trade.start
            or trade.pnl
            != trade.side * (trade.exit - trade.price) - trade.fees - trade.swaps
        ):
            raise ValueError(("ledger invariant", j))
        day = m // 1440
        exits[trade.reason] += 1
        net += trade.pnl
        first = j
        while True:
            flags += int(b[j][6] == 0 or b[j][6] > 100)
            if b[j][0] == trade.end:
                break
            j += 1
        missing = trade.end - trade.start - (j - first)
        if missing:
            uncertain.append(
                dict(entry_server=stamp(m).strftime("%F %R"), missing=missing)
            )
    if sum(exits.values()) != count:
        raise ValueError("trade count mismatch")
    return dict(
        signals=dict(sides),
        trades=count,
        net_points=net,
        flagged_position_minutes=flags,
        trades_across_gaps=uncertain,
        exits=dict(exits),
        ledger_sha256=digest(folder / "ledger.csv"),
    )


def diagnostics(b, folder):
    spreads = Counter()
    friday_closes = Counter()
    ny = ZoneInfo("America/New_York")
    changes = []
    gaps = Counter()
    with (folder / "gaps.csv").open("x") as out:
        writer = csv.writer(out)
        writer.writerow(
            [
                "previous_server",
                "next_server",
                "missing_utc_minutes",
                "offset_delta_minutes",
            ]
        )
        for i, row in enumerate(b):
            spreads[row[6]] += 1
            if not i:
                continue
            t, m = row[:2]
            prev, local = b[i - 1][:2]
            if local // 1440 != m // 1440 and stamp(local).weekday() == 4:
                friday_closes[stamp(prev).astimezone(ny).strftime("%H:%M")] += 1
            shift = m - local - (t - prev)
            if t - prev == 1 and not shift:
                continue
            before, after = stamp(local).strftime("%F %R"), stamp(m).strftime("%F %R")
            writer.writerow([before, after, t - prev - 1, shift])
            if shift:
                changes.append([before, after, local - prev, m - t])
            if t > prev + 1:
                gaps["minutes"] += t - prev - 1
                gaps["under_hour" if t - prev - 1 < 60 else "at_least_hour"] += 1
    return dict(
        gaps=dict(gaps),
        friday_last_bar_new_york=dict(friday_closes),
        assumed_offset_changes=changes,
        spread_histogram=dict(spreads),
        zero=spreads[0],
        above100=sum(n for x, n in spreads.items() if x > 100),
    )


def audit(path, zone, folder):
    if digest(path) != EXPECTED:
        raise ValueError("FxPro ZIP SHA-256 mismatch")
    b, meta = load(path, zone, "FxPro")
    if (
        meta["sha256"] != EXPECTED
        or len(b) != 999505
        or meta["first"][:10] != "2024-04-17"
        or meta["last"][:10] != "2026-12-23"
    ):
        raise ValueError("unexpected archive coverage")
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    meta.update(diagnostics(b, folder))
    meta["control"] = check_control(b, folder)
    meta["status"] = (
        "M1 only; broker timezone and tariffs require external verification"
    )
    (folder / "audit.json").write_text(json.dumps(meta, indent=2))
    print(json.dumps(meta["control"]))


if __name__ == "__main__":
    import sys

    audit(sys.argv[1], sys.argv[2], Path(sys.argv[3]))
