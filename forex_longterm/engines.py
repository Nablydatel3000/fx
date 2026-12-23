from typing import NamedTuple
from market import Cost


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


def reference(b, events, p, r=Cost(), a=0, z=None):
    """Chronological, absolute Bid/Ask levels."""
    z = len(b) if z is None else z
    orders = iter(events)
    next_i, direction = next(orders, (z, 0))
    active = False
    day = None
    for i in range(a, z):
        t, m, o, h, l, c, s = b[i]
        if r.spread is not None:
            s = r.spread
        today = m // 1440
        while next_i < i:
            next_i, direction = next(orders, (z, 0))
        if not active:
            if (
                i != next_i
                or (p.once and day == today)
                or (not p.carry and m % 1440 >= 1410)
            ):
                continue
            if (
                p.sl < s + r.limit + r.slip
                or r.skip
                and (t * 2654435761 % 4294967296) % r.skip == 0
            ):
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
        for date in range(previous, today):
            weekday = (date + 3) % 7
            if weekday < 5:
                swap += r.swap * (3 if weekday == 2 else 1)
        previous = today
        bid = o if buy else o + s
        adverse = l if buy else h + s
        favorable = h if buy else l + s
        close = c if buy else c + s
        costs = r.fee + swap + r.slip
        profit = (bid - price) * d - costs
        target = bid
        reason = None
        low = min(low, profit)
        high = max(high, profit)
        if (bid - sl) * d <= 0:
            reason = "SL"
        elif (bid - tp) * d >= 0:
            reason = "TP"
        elif not p.carry and (today != day or m % 1440 >= 1410):
            reason = "calendar"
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
                    if (bid - be) * d < r.limit:
                        pending = True
                    else:
                        sl = be
                        changes.append((t, sl))
        if not reason:
            if (adverse - sl) * d <= 0:
                reason, target = "SL", sl
                low = min(low, d * (sl - price) - costs)
            else:
                low = min(low, d * (adverse - price) - costs)
                # Once armed, F is a nearer exit on the same favorable path.
                # A tied or closer broker target retains priority.
                trigger = price + d * (costs + 1)
                if (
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
                        if (favorable - price) * d >= 2 * p.trail:
                            second = True
                        proposed = favorable - d * (
                            p.trail * 3 // 5 if second else p.trail
                        )
                        if (proposed - sl) * d > 0 and (close - proposed) * d >= max(
                            1, r.limit
                        ):
                            sl = proposed
                            changes.append((t, sl))
        if reason:
            out = target - d * r.slip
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
                r.fee,
                swap,
                2 * r.slip,
                entryspread if buy else s,
                (out - price) * d - r.fee - swap,
                low,
                high,
            )
            active = False


def fast(b, events, p, r=Cost(), a=0, z=None, mark=None):
    """Sparse event loop, signed distances from fill. mark(t,net,quote,phase)."""
    end = len(b) if z is None else z
    used = a - 1
    lastday = -1
    for i, d in events:
        if i <= used or i >= end:
            continue
        start, local, op, _, _, _, sp = b[i]
        spread = sp if r.spread is None else r.spread
        date = local // 1440
        if p.once and date == lastday or not p.carry and local % 1440 >= 1410:
            continue
        if spread + r.slip + r.limit > p.sl or (
            r.skip and not (start * 2654435761 % 4294967296) % r.skip
        ):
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
            if r.spread != None:
                s = r.spread
            while date < m // 1440:
                w = (date + 3) % 7
                swap += r.swap * (1, 1, 3, 1, 1, 0, 0)[w]
                date += 1
            base = entry - (s if d < 0 else 0)
            x = d * (o - base)
            worst, best = (l - base, h - base) if d > 0 else (base - h, base - l)
            fee = r.slip + r.fee + swap
            net = x - fee
            mae = min(mae, net)
            mfe = max(mfe, net)
            if mark:
                mark(t, net, entry + d * x, "open")
            why = ""
            if x <= stop:
                why = "SL"
            elif x >= take:
                why = "TP"
            elif not p.carry and m >= lastday * 1440 + 1410:
                why = "calendar"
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
                    if net < r.limit:
                        liquidate = j + 1
                    else:
                        stop = fee
                        history.append((t, entry + d * stop))
            if not why:
                bottom = max(worst, stop)
                mae = min(mae, bottom - fee)
                if mark:
                    mark(t, bottom - fee, entry + d * bottom, "low")
                if worst <= stop:
                    why, x = "SL", stop
                else:
                    # Clip the excursion and equity marks at the first fill.
                    armed = p.model == "F" and t >= due
                    ceiling = min(take, fee + 1) if armed else take
                    top = min(best, ceiling)
                    mfe = max(mfe, top - fee)
                    if mark:
                        mark(t, top - fee, entry + d * top, "high")
                    if best >= ceiling:
                        why, x = ("TP" if ceiling == take else "F"), ceiling
                    elif j + 1 == end:
                        why, x = "boundary", d * (c - base)
                    else:
                        if mark:
                            mark(t, d * (c - base) - fee, c + entry - base, "close")
                        if p.trail and best >= p.trail:
                            stage = max(stage, min(2, best // p.trail))
                            new = best - (p.trail if stage == 1 else 3 * p.trail // 5)
                            if stop < new <= d * (c - base) - max(r.limit, 1):
                                history.append((t, entry + d * new))
                                stop = new
            if why:
                fill = entry + d * (x - r.slip)
                if mark:
                    mark(t, x - fee, fill, "exit")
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
                    r.fee,
                    swap,
                    r.slip * 2,
                    spread if d > 0 else s,
                    x - fee,
                    mae,
                    mfe,
                )
                used = j
                break
