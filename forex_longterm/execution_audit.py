"""Fixed Adaptive Pullback B replay. No fitting or strategy selection."""

import csv, json, sys
from pathlib import Path
from collections import Counter
from dataclasses import replace
from market import Config, signals, stamp, minute, load, digest
from fxpro_audit import EXPECTED, control_events
from research import BASE
from engines import reference, fast

P = Config()
SCENARIOS = dict(
    H0=replace(BASE, fee=0, slip=0),
    H2=replace(BASE, fee=0),
    F14=replace(BASE, fee=0, slip=0, spread=14),
    BASE=BASE,
)
START = minute("2026-09-01")
END = minute("2026-12-08")


def require(ok, where):
    if not ok:
        raise ValueError(where)


def label(t):
    return stamp(t).strftime("%Y-%m-%d %H:%M")


def price(v):
    return f"{v/100000:.5f}"


def money(v):
    return f"{v/100:.2f}"


def gap_analysis(b):
    # Diagnostic only. Prior 21 M30 closes must actually exist.
    lookup = {}
    affected = Counter()
    observed = []
    gaps = Counter()
    last = None
    for i, (t, m, o, h, l, c, s) in enumerate(b):
        if last is not None and t > last + 1:
            missing = t - last - 1
            if missing < 60:
                gaps["minutes"] += missing
                gaps["intervals"] += 1
                affected_at = t
            else:
                lookup.clear()
                affected_at = None
        if last is None:
            affected_at = None
        last = t
        if m % 30 == 0 and 14 <= m // 60 % 24 < 18:
            if affected_at is not None and t - affected_at < 630:
                affected["slots"] += 1
                if not all(m - 1 - 30 * k in lookup for k in range(21)):
                    affected["missing_close"] += 1
                else:
                    delta = lookup[m - 1] - lookup[m - 601]
                    step = lookup[m - 1] - lookup[m - 31]
                    if abs(delta) > 100 and delta * step < 0:
                        observed.append((i, 1 if delta > 0 else -1))
        if m % 30 == 29:
            lookup[m] = c
            lookup.pop(m - 630, None)
            if len(lookup) > 50:
                lookup = {k: v for k, v in lookup.items() if k >= m - 600}
    return dict(gaps=gaps, affected=affected, extra_signals=len(observed)), observed


def verify(b, idx, tr, r):
    # Reconstruct each minute independently, checking SL as it existed BEFORE the bar.
    t, m, o, _, _, _, s = b[idx]
    d = tr.side
    spread = s if r.spread is None else r.spread
    expected = o + (spread if d == 1 else 0) + d * r.slip
    require(
        tr.start == t
        and 840 <= m % 1440 < 1080
        and m % 30 == 0
        and tr.price == expected,
        t,
    )
    require((tr.sl, tr.tp) == (expected - d * 200, expected + d * 400), t)
    stop = tr.sl
    history = []
    check = "not_reached"
    second = False
    gaps = []
    prev = t
    ambiguous = 0
    phase = "open"
    j = idx
    while True:
        u, server, op, hi, lo, close, s = b[j]
        require(u <= tr.end, (t, "missed exit"))
        if u > prev + 1:
            gaps.append([label(server - (u - prev) + 1), u - prev - 1, price(stop)])
        prev = u
        ask = (s if r.spread is None else r.spread) if d == -1 else 0
        quote = op + ask
        bad = (lo if d == 1 else hi) + ask
        good = (hi if d == 1 else lo) + ask
        if d * (quote - stop) <= 0:
            reason = "SL"
            break
        if d * (quote - tr.tp) >= 0:
            reason = "TP"
            break
        if server >= m // 1440 * 1440 + 1410:
            reason = "calendar"
            break
        if u >= t + 120 and check == "not_reached":
            lock = d * (stop - expected) - r.fee - r.slip
            floating = d * (quote - expected) - r.fee - r.slip
            check = [label(server), floating, lock]
            if min(lock, floating) <= 0:
                reason = "B"
                break
        if d * (bad - stop) <= 0:
            ambiguous = int(d * (good - tr.tp) >= 0)
            reason, quote, phase = "SL", stop, "intrabar"
            break
        if d * (good - tr.tp) >= 0:
            reason, quote, phase = "TP", tr.tp, "intrabar"
            break
        excursion = d * (good - expected)
        second = second or excursion >= 200
        candidate = good - d * (60 if second else 100)
        if (
            excursion >= 100
            and d * (candidate - stop) > 0
            and d * (close + ask - candidate) >= r.limit
        ):
            stop = candidate
            history.append((u, stop))
        j += 1
    require(tuple(history) == tr.changes, (t, "trailing"))
    fill = quote - d * r.slip
    require(
        (u, reason, fill, d * (fill - expected) - r.fee)
        == (tr.end, tr.reason, tr.exit, tr.pnl),
        (t, "settlement"),
    )
    return dict(
        b_check=check,
        phase=phase,
        ambiguous=ambiguous,
        gaps=gaps,
        second=second,
        final_sl=price(stop),
    )


def summarize(trades):
    win = sum(max(0, x.pnl) for x in trades)
    loss = sum(max(0, -x.pnl) for x in trades)
    return dict(
        n=len(trades),
        net=money(win - loss),
        pf=round(win / loss, 4) if loss else None,
        wins=sum(x.pnl > 0 for x in trades),
        exits=Counter(x.reason for x in trades),
    )


def export(folder, name, b, events, trades, cost):
    indices = {b[i][0]: i for i, d in events}
    stats = Counter()
    flagged = []
    with (folder / (name + ".csv")).open("x") as out:
        writer = csv.writer(out)
        writer.writerow(
            "entry_server,direction,entry,initial_sl,tp,sl_changes_bar_server,final_sl,B_time_net_locked,exit_server,phase,exit,reason,commission_points,slippage_total_points,spread_points,swaps_points,net_points,net_usd,missing_start_count_stop".split(
                ","
            )
        )
        for tr in trades:
            i = indices[tr.start]
            audit = verify(b, i, tr, cost)
            local = b[i][1]
            clock = lambda t: label(local + t - tr.start)
            require(local // 1440 == (local + tr.end - tr.start) // 1440, tr.start)
            stats["changes"] += len(tr.changes)
            stats["second"] += int(audit["second"])
            stats["ambiguous"] += audit["ambiguous"]
            stats["held_after_B"] += int(
                isinstance(audit["b_check"], list) and tr.reason != "B"
            )
            if tr.reason == "calendar":
                require(clock(tr.end).endswith("23:30"), tr.end)
            if audit["gaps"]:
                flagged.append([clock(tr.start), audit["gaps"], tr.pnl, tr.reason])
            writer.writerow(
                [
                    clock(tr.start),
                    "BUY" if tr.side == 1 else "SELL",
                    price(tr.price),
                    price(tr.sl),
                    price(tr.tp),
                    json.dumps([(clock(t), price(x)) for t, x in tr.changes]),
                    audit["final_sl"],
                    json.dumps(audit["b_check"]),
                    clock(tr.end),
                    audit["phase"],
                    price(tr.exit),
                    tr.reason,
                    tr.fees,
                    tr.slippage,
                    tr.spread,
                    tr.swaps,
                    tr.pnl,
                    money(tr.pnl),
                    json.dumps(audit["gaps"]),
                ]
            )
    return dict(**summarize(trades), checks=stats, flagged=flagged)


def replay(b, events, cost, a, z):
    left = list(reference(b, events, P, cost, a, z))
    right = list(fast(b, events, P, cost, a, z))
    require(left == right, "engine mismatch")
    return left


def run(path, folder):
    require(digest(path) == EXPECTED, "checksum")
    b, meta = load(path, "Europe/Helsinki", "FxPro")
    require(meta["sha256"] == EXPECTED and len(b) == 999505, "archive")
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    events = list(signals(b, P, 0, len(b)))
    require(events == list(control_events(b)), "signals")
    a = next(i for i, row in enumerate(b) if row[1] >= START)
    z = next(i for i in range(a, len(b)) if b[i][1] >= END)
    period = list(signals(b, P, a, z))
    require(period == [(i, d) for i, d in events if a <= i < z], "warmup")
    gaps, extra = gap_analysis(b)
    extended = sorted(events + extra)
    summary = dict(signals=len(events), period_signals=len(period), gap_analysis=gaps)
    months = {
        f"{y}-{m:02}": {}
        for y in range(2024, 2027)
        for m in range(1, 13)
        if y > 2024 or m >= 4
    }
    for name, cost in SCENARIOS.items():
        full = replay(b, events, cost, 0, len(b))
        short = replay(b, period, cost, a, z)
        require(short == [tr for tr in full if b[a][0] <= tr.start < b[z][0]], "period")
        alternative = replay(b, extended, cost, 0, len(b))
        result = export(folder, name + "_full", b, events, full, cost)
        result["period"] = export(folder, name + "_period", b, period, short, cost)
        result["diagnostic"] = summarize(alternative)
        result["different_trades"] = len(set(alternative) - set(full))
        summary[name] = result
        index = {b[i][0]: label(b[i][1])[:7] for i, d in events}
        for month, row in months.items():
            row[name] = summarize([tr for tr in full if index[tr.start] == month])
        print(name, result, flush=True)
    with (folder / "monthly.csv").open("x") as f:
        w = csv.writer(f)
        w.writerow(
            ["month", "partial", "scenario", "n", "net_usd", "profit_factor", "wins"]
        )
        for month, row in months.items():
            for name, r in row.items():
                w.writerow(
                    [
                        month,
                        month in ("2024-04", "2026-12"),
                        name,
                        r["n"],
                        r["net"],
                        r["pf"],
                        r["wins"],
                    ]
                )
    (folder / "summary.json").write_text(json.dumps(summary, indent=2))
    print(gaps)


if __name__ == "__main__":
    run(sys.argv[1], Path(sys.argv[2]))
