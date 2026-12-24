"""One continuous account across frozen OOS windows, including held positions."""

from dataclasses import dataclass
from bisect import bisect_right
from datetime import datetime, timezone
import calendar
from execution import reference, fast


def month(t):
    return datetime.fromtimestamp(t * 60, timezone.utc).strftime("%Y-%m")


@dataclass(frozen=True)
class Window:
    start: int
    end: int
    events: tuple
    config: object
    frozen_at: int


def validate_windows(windows):
    previous = None
    for w in windows:
        if (
            w.end <= w.start
            or w.frozen_at > w.start
            or (previous is not None and w.start != previous)
        ):
            raise ValueError("windows must be contiguous and frozen before test")
        if any(not w.start <= i < w.end or side not in (-1, 1) for i, side in w.events):
            raise ValueError("event outside frozen window")
        if list(w.events) != sorted(set(w.events)) or len(
            {i for i, d in w.events}
        ) != len(w.events):
            raise ValueError("duplicate or unordered events")
        previous = w.end


def continuous(b, windows, r, engine=fast):
    windows = list(windows)
    if not windows:
        raise ValueError("empty windows")
    validate_windows(windows)
    starts = [w.start for w in windows]

    def policy(i, d):
        return windows[bisect_right(starts, i) - 1].config

    events = [event for w in windows for event in w.events]
    # Single generator and Book. A boundary never closes an existing position.
    gen = engine(
        b,
        events,
        windows[0].config,
        r,
        windows[0].start,
        windows[-1].end,
        policy=policy,
    )
    trades = []
    while True:
        try:
            trades.append(next(gen))
        except StopIteration as done:
            book = done.value
            break
    if book.balance != r.deposit + sum(t.pnl for t in trades):
        raise ValueError("account reconciliation")
    monthly = {}
    first = b[windows[0].start][1]
    last = b[windows[-1].end - 1][1]
    for local in range(first // 1440 * 1440, (last // 1440 + 1) * 1440, 1440):
        monthly.setdefault(month(local), 0)

    # Binary search avoids allocating a full timestamp->bar dictionary.
    def server(utc):
        lo, hi = windows[0].start, windows[-1].end
        while lo < hi:
            mid = (lo + hi) // 2
            if b[mid][0] < utc:
                lo = mid + 1
            else:
                hi = mid
        return b[lo][1]

    for tr in trades:
        monthly[month(server(tr.end))] += tr.pnl
    complete = {}
    for m in monthly:
        y, mo = map(int, m.split("-"))
        start = calendar.timegm((y, mo, 1, 0, 0, 0)) // 60
        stop = start + calendar.monthrange(y, mo)[1] * 1440
        complete[m] = first <= start and last >= stop - 1
    full = [v for m, v in monthly.items() if complete[m]]
    wins = sum(max(t.pnl, 0) for t in trades)
    loss = -sum(min(t.pnl, 0) for t in trades)
    metrics = dict(
        deposit_cents=r.deposit,
        balance_cents=book.balance,
        net_cents=book.balance - r.deposit,
        trades=len(trades),
        entry_attempts=book.entry_attempts,
        margin_rejections=book.margin_rejections,
        stopouts=book.stopouts,
        target_days=book.targets,
        stop_reason=book.reason,
        survived=not book.stopped,
        monthly_cents=monthly,
        complete_months=complete,
        worst_month_cents=min(monthly.values()),
        worst_full_month_cents=min(full) if full else None,
        profitable_months=sum(v > 0 for v in monthly.values()),
        drawdown_cents=book.drawdown,
        minimum_equity_cents=book.minimum,
        profit_factor=wins / loss if loss else None,
    )
    return trades, book, metrics


def differential(b, windows, r):
    left, book, m = continuous(b, windows, r, reference)
    right, other, metrics = continuous(b, windows, r, fast)
    if left != right or vars(book) != vars(other) or m != metrics:
        raise ValueError("continuous engine mismatch")
    return right, other, metrics


def rank(metrics):
    # Short training assessments have partial months. Their minimum calendar-bin
    # profit is explicit and must not be presented as a verified monthly floor.
    return (
        int(metrics["survived"]),
        metrics["worst_month_cents"],
        metrics["profitable_months"],
        metrics["target_days"],
        -metrics["drawdown_cents"],
        metrics["net_cents"],
    )
