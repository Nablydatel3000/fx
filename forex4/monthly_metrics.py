"""Server-calendar realized and mark-to-market net results, no month resets."""

import calendar, statistics
from datetime import datetime, timezone


def label(t):
    return datetime.fromtimestamp(t * 60, timezone.utc).strftime("%Y-%m")


def calendar_months(first, last):
    y, m = map(int, label(first).split("-"))
    end = label(last)
    out = []
    while True:
        name = f"{y}-{m:02}"
        out.append(name)
        if name == end:
            return out
        m += 1
        if m == 13:
            y += 1
            m = 1


def server_time(b, t):
    lo, hi = 0, len(b)
    while lo < hi:
        k = (lo + hi) // 2
        if b[k][0] < t:
            lo = k + 1
        else:
            hi = k
    if lo == len(b) or b[lo][0] != t:
        raise ValueError("trade time not in dataset")
    return b[lo][1]


def summary(b, trades, book, first, last):
    months = calendar_months(first, last)
    realized = dict.fromkeys(months, 0)
    for t in trades:
        realized[label(server_time(b, t.end))] += t.pnl
    monthly = {}
    prior = book.r.deposit
    current = prior
    for month in months:
        current = book.month_equity.get(month, current)
        monthly[month] = current - prior
        prior = current
    complete = {}
    for name in months:
        y, m = map(int, name.split("-"))
        start = calendar.timegm((y, m, 1, 0, 0, 0)) // 60
        stop = start + calendar.monthrange(y, m)[1] * 1440
        complete[name] = first <= start and last >= stop - 1
    full = [v for name, v in monthly.items() if complete[name]]
    wins = sum(max(0, t.pnl) for t in trades)
    loss = -sum(min(0, t.pnl) for t in trades)
    streak = longest = 0
    for t in trades:
        streak = streak + 1 if t.pnl < 0 else 0
        longest = max(longest, streak)
    if sum(realized.values()) != book.balance - book.r.deposit:
        raise ValueError("realized reconciliation")
    if sum(monthly.values()) != book.balance - book.r.deposit:
        raise ValueError("equity reconciliation (position not liquidated at end)")
    return dict(
        trades=len(trades),
        net_cents=book.balance - book.r.deposit,
        monthly_cents=monthly,
        realized_monthly_cents=realized,
        complete_months=complete,
        full_months=len(full),
        positive_full_months=sum(v > 0 for v in full),
        negative_full_months=sum(v < 0 for v in full),
        zero_full_months=sum(v == 0 for v in full),
        positive_fraction=sum(v > 0 for v in full) / len(full) if full else None,
        worst_full_month_cents=min(full) if full else None,
        best_full_month_cents=max(full) if full else None,
        average_full_month_cents=statistics.mean(full) if full else None,
        median_full_month_cents=statistics.median(full) if full else None,
        drawdown_cents=book.drawdown,
        profit_factor=wins / loss if loss else None,
        max_loss_run=longest,
        minimum_equity_cents=book.minimum,
        required_capital_cents=book.required_capital_cents,
        balance_cents=book.balance,
        margin_rejections=book.margin_rejections,
        stopouts=book.stopouts,
        survived=not book.stopped,
    )


def stability(m):
    return (
        m["positive_fraction"] or 0,
        m["positive_full_months"],
        m["net_cents"],
        -m["drawdown_cents"],
    )


def profit(m):
    return (m["net_cents"], m["positive_fraction"] or 0, -m["drawdown_cents"])
