from typing import NamedTuple
from broker import Broker, Book
from strategy import second_trigger, second_distance
from dataclasses import dataclass


class Trade(NamedTuple):
    start: int
    side: int
    price: int
    sl: int
    tp: int
    changes: tuple
    end: int
    exit: int
    reason: str
    fees: int
    swaps: int
    slippage: int
    spread: int
    pnl: int
    mae: int
    mfe: int


def reference(b, events, p, r=Broker(), a=0, z=None, policy=None):
    """Chronological, absolute Bid/Ask levels."""
    z = len(b) if z is None else z
    book = Book(r)
    orders = iter(events)
    next_i, direction = next(orders, (z, 0))
    active = False
    day = None
    for i in range(a, z):
        t, m, o, h, l, c, s = b[i]
        if r.fixed_spread is not None:
            s = r.fixed_spread
        if book.stopped:
            break
        today = m // 1440
        book.roll(today)
        while next_i < i:
            next_i, direction = next(orders, (z, 0))
        if not active:
            if i != next_i:
                continue
            if policy is not None:
                p = policy(i, direction)
            if not p.carry and m % 1440 >= 1410:
                continue
            if p.sl < s + r.min_stop + r.slip:
                continue
            if not book.enter(o, s):
                continue
            d = direction
            buy = d == 1
            price = o + s + r.slip if buy else o - r.slip
            sl = initial = price - d * p.sl
            tp = price + d * p.sl * p.rr
            opened, day, entryspread = t, today, s
            active = True
            changes = []
            pending = done = second = False
            swap = 0
            low = high = 0
            previous = today
        book.clock(t, m)
        for date in range(previous, today):
            weekday = (date + 3) % 7
            if weekday < 5:
                swap += (r.swap_buy if buy else r.swap_sell) * (
                    3 if weekday == 2 else 1
                )
        previous = today
        bid = o if buy else o + s
        adverse = l if buy else h + s
        favorable = h if buy else l + s
        close = c if buy else c + s
        costs = r.commission + swap + r.slip
        profit = (bid - price) * d - costs
        target = bid
        reason = None
        low = min(low, profit)
        high = max(high, profit)
        liquidation = (bid - price) * d - costs
        barrier = book.boundary(price, d, 0 if buy else s, costs)
        account_sl = price + d * barrier
        book.mark(o, liquidation)
        if liquidation + book.balance <= 0 or (bid - price) * d <= barrier:
            reason = "stopout"
        elif (bid - sl) * d <= 0:
            reason = "SL"
        elif (bid - tp) * d >= 0:
            reason = "TP"
        elif not p.carry and (today != day or m % 1440 >= 1410):
            reason = "calendar"
        elif liquidation >= book.remaining():
            reason = "daily_target"
        elif pending:
            reason = "G_limit"
        elif t - opened >= p.hold and not done:
            model = p.model
            done = model != "F"
            if model == "A":
                reason = model
            if model == "B" and (profit <= 0 or (sl - price) * d <= costs):
                reason = model
            if model in ("D", "G") and profit < (1 if model == "D" else p.threshold):
                reason = model
            if model in ("E", "F") and profit >= 1:
                reason = model
            if model == "G" and not reason:
                be = price + costs * d
                if (be - sl) * d > 0:
                    if (bid - be) * d < r.min_stop:
                        pending = True
                    else:
                        sl = be
                        changes.append((t, sl))
        if not reason:
            protective = sl if (sl - account_sl) * d > 0 else account_sl
            movement = max((adverse - price) * d, (protective - price) * d)
            book.mark(price + d * movement - (s if not buy else 0), movement - costs)
            protective_reason = "SL" if protective == sl else "stopout"
            if (adverse - protective) * d <= 0:
                reason, target = protective_reason, protective
                low = min(low, d * (target - price) - costs)
            elif (adverse - sl) * d <= 0:
                reason, target = "SL", sl
                low = min(low, d * (sl - price) - costs)
            else:
                low = min(low, d * (adverse - price) - costs)
                # Once armed, F is a nearer exit on the same favorable path.
                # A tied or closer broker target retains priority.
                trigger = price + d * (costs + 1)
                daily = price + d * (costs + book.remaining())
                if (
                    (tp - daily) * d >= 0
                    and (favorable - daily) * d >= 0
                    and not (
                        p.model == "F"
                        and t - opened >= p.hold
                        and (trigger - daily) * d < 0
                    )
                ):
                    reason, target = "daily_target", daily
                    high = max(high, (daily - price) * d - costs)
                elif (
                    p.model == "F"
                    and t - opened >= p.hold
                    and (tp - trigger) * d > 0
                    and (favorable - trigger) * d >= 0
                ):
                    reason, target = "F", trigger
                    high = max(high, 1)
                elif (favorable - tp) * d >= 0:
                    reason, target = "TP", tp
                    high = max(high, (tp - price) * d - costs)
                else:
                    high = max(high, (favorable - price) * d - costs)
                    if i == z - 1:
                        reason, target = "boundary", close
                    elif p.trail and (favorable - price) * d >= p.trail:
                        if (favorable - price) * d >= second_trigger(p):
                            second = True
                        proposed = favorable - d * (
                            second_distance(p) if second else p.trail
                        )
                        if (proposed - sl) * d > 0 and (close - proposed) * d >= max(
                            1, r.min_stop
                        ):
                            sl = proposed
                            changes.append((t, sl))
        if reason and target != bid:
            book.mark(target - (s if not buy else 0), (target - price) * d - costs)
        elif not reason:
            book.mark(
                favorable - (s if not buy else 0), (favorable - price) * d - costs
            )
        if not reason:
            book.mark(close - (s if not buy else 0), (close - price) * d - costs)
            book.previous_equity = book.balance + (close - price) * d - costs
        if reason:
            out = target - d * r.slip
            book.mark(
                out - (s if not buy else 0), (out - price) * d - r.commission - swap
            )
            book.close((out - price) * d - r.commission - swap, reason)
            yield Trade(
                opened,
                d,
                price,
                initial,
                tp,
                tuple(changes),
                t,
                out,
                reason,
                r.commission,
                swap,
                2 * r.slip,
                entryspread if buy else s,
                (out - price) * d - r.commission - swap,
                low,
                high,
            )
            active = False
    if not book.stopped and z > a:
        book.roll(b[z - 1][1] // 1440)
    return book


def fast(b, events, p, r=Broker(), a=0, z=None, mark=None, policy=None):
    """Sparse event loop, signed distances from fill. mark(t,net,quote,phase)."""
    end = len(b) if z is None else z
    book = Book(r)
    used = a - 1
    lastday = -1
    for i, d in events:
        if book.stopped:
            break
        if i <= used or i >= end:
            continue
        if policy is not None:
            p = policy(i, d)
        start, local, op, _, _, _, sp = b[i]
        spread = sp if r.fixed_spread is None else r.fixed_spread
        date = local // 1440
        book.roll(date)
        if not p.carry and local % 1440 >= 1410:
            continue
        if spread + r.slip + r.min_stop > p.sl:
            continue
        if not book.enter(op, spread):
            continue
        lastday = date
        entry = op + (spread if d > 0 else 0) + d * r.slip
        stop = -p.sl
        take = p.sl * p.rr
        history = []
        stage = swap = mae = mfe = 0
        due = start + p.hold
        liquidate = None
        if mark:
            mark(start, 0, entry, "entry")
        for j in range(i, end):
            t, m, o, h, l, c, s = b[j]
            book.clock(t, m)
            book.roll(m // 1440)
            if r.fixed_spread != None:
                s = r.fixed_spread
            while date < m // 1440:
                w = (date + 3) % 7
                swap += (r.swap_buy if d > 0 else r.swap_sell) * (1, 1, 3, 1, 1, 0, 0)[
                    w
                ]
                date += 1
            base = entry - (s if d < 0 else 0)
            x = d * (o - base)
            worst, best = (l - base, h - base) if d > 0 else (base - h, base - l)
            fee = r.slip + r.commission + swap
            net = x - fee
            book.mark(o, net)
            mae = min(mae, net)
            mfe = max(mfe, net)
            if mark:
                mark(t, net, entry + d * x, "open")
            why = ""
            barrier = book.boundary(entry, d, s if d < 0 else 0, fee)
            if x <= barrier or book.balance + net <= 0:
                why = "stopout"
            elif x <= stop:
                why = "SL"
            elif x >= take:
                why = "TP"
            elif not p.carry and m >= lastday * 1440 + 1410:
                why = "calendar"
            elif net >= book.remaining():
                why = "daily_target"
            elif liquidate is not None and j >= liquidate:
                why = "G_limit"
            elif t >= due:
                code = p.model
                if code != "F":
                    due = float("inf")
                if {
                    "A": True,
                    "B": min(net, stop - fee) <= 0,
                    "C": False,
                    "D": net < 1,
                    "E": net > 0,
                    "F": net > 0,
                    "G": net < p.threshold,
                }[code]:
                    why = code
                elif code == "G" and stop < fee:
                    if net < r.min_stop:
                        liquidate = j + 1
                    else:
                        stop = fee
                        history.append((t, entry + d * stop))
            if not why:
                protection = max(stop, barrier)
                bottom = max(worst, protection)
                mae = min(mae, bottom - fee)
                book.mark(entry + d * bottom - (s if d < 0 else 0), bottom - fee)
                if mark:
                    mark(t, bottom - fee, entry + d * bottom, "low")
                if worst <= protection:
                    why, x = ("SL" if stop > barrier else "stopout"), protection
                else:
                    # Clip the excursion and equity marks at the first fill.
                    armed = p.model == "F" and t >= due
                    daily = fee + book.remaining()
                    ceiling = min(take, fee + 1, daily) if armed else min(take, daily)
                    top = min(best, ceiling)
                    mfe = max(mfe, top - fee)
                    book.mark(entry + d * top - (s if d < 0 else 0), top - fee)
                    if mark:
                        mark(t, top - fee, entry + d * top, "high")
                    if best >= ceiling:
                        why, x = (
                            "daily_target"
                            if ceiling == daily
                            else "TP" if ceiling == take else "F"
                        ), ceiling
                    elif j + 1 == end:
                        why, x = "boundary", d * (c - base)
                    else:
                        if mark:
                            mark(t, d * (c - base) - fee, c + entry - base, "close")
                        if p.trail and best >= p.trail:
                            stage = max(stage, 2 if best >= second_trigger(p) else 1)
                            new = best - (p.trail if stage == 1 else second_distance(p))
                            if stop < new <= d * (c - base) - max(r.min_stop, 1):
                                history.append((t, entry + d * new))
                                stop = new
            if not why:
                book.mark(c, d * (c - base) - fee)
                book.previous_equity = book.balance + d * (c - base) - fee
            if why:
                fill = entry + d * (x - r.slip)
                if mark:
                    mark(t, x - fee, fill, "exit")
                book.mark(fill - (s if d < 0 else 0), x - fee)
                book.close(x - fee, why)
                yield Trade(
                    start,
                    d,
                    entry,
                    entry - d * p.sl,
                    entry + d * take,
                    tuple(history),
                    t,
                    fill,
                    why,
                    r.commission,
                    swap,
                    r.slip * 2,
                    spread if d > 0 else s,
                    x - fee,
                    mae,
                    mfe,
                )
                used = j
                break

    if not book.stopped and end > a:
        book.roll(b[end - 1][1] // 1440)
    return book


def replay(engine, b, events, p, r):
    iterator = engine(b, events, p, r)
    trades = []
    while True:
        try:
            trades.append(next(iterator))
        except StopIteration as done:
            return trades, done.value
