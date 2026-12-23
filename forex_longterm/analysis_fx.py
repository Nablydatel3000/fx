from array import array
import statistics as st, random, math
from collections import Counter
from market import stamp, signals
from engines import fast


class Draw:
    def __init__(self):
        self.peak = self.dd = self.floor = self.duration = self.recovery = 0
        self.since = None

    def add(self, t, x):
        self.floor = min(x, self.floor)
        self.dd = max(self.dd, self.peak - x)
        if self.since != None:
            self.duration = max(self.duration, t - self.since)
        if x >= self.peak:
            if self.since != None:
                self.recovery = max(self.recovery, t - self.since)
            self.peak = x
            self.since = None
        elif self.since == None:
            self.since = t


def blocks(n, rng):
    length = max(1, round(n ** (1 / 3)))
    for i in range(0, n, length):
        j = rng.randrange(n)
        for k in range(min(length, n - i)):
            yield (j + k) % n


class Margin:
    def __init__(self, lev, stopout):
        self.lev, self.so = lev, stopout
        self.rows = {
            d: dict(max_margin=0, min_level=None, dd_pct=0, peak=d, failure=None)
            for d in (20, 30, 50, 100, 200, 500)
        }
        self.need = self.required = 0
        self.history = array("d")

    def update(self, t, e, q, phase, balance):
        margin = q / (100 * self.lev)
        threshold = margin if phase == "entry" else self.so * margin
        self.need = max(self.need, threshold - e + 0.01)
        self.required = max(self.required, threshold - e + balance + 0.01)
        for dep, row in self.rows.items():
            if row["failure"]:
                continue
            value = dep + e
            row["peak"] = max(value, row["peak"])
            row["dd_pct"] = max(row["dd_pct"], 100 * (1 - value / row["peak"]))
            if value <= threshold:
                row["failure"] = [t, "insufficient" if phase == "entry" else "stop-out"]
                if phase == "entry":
                    continue
            row["max_margin"] = max(row["max_margin"], margin)
            level = value * 100 / margin
            if row["min_level"] == None or row["min_level"] > level:
                row["min_level"] = level

    def finish(self, pnl):
        self.history.extend((self.required, pnl))
        self.required = 0

    def report(self, progress=None):
        rng = random.Random(42)
        trials = []
        for _ in range(500):
            if progress:
                progress()
            cash = need = 0
            for i in blocks(len(self.history) // 2, rng):
                req, pnl = self.history[2 * i : 2 * i + 2]
                need = max(need, req - cash)
                cash += pnl
            trials.append(need)
        for d, r in self.rows.items():
            r["failure_probability"] = sum(x > d for x in trials) / 500
        return dict(
            stopout=self.so,
            required=math.ceil(self.need * 100) / 100,
            accounts=self.rows,
        )


def evaluate(b, p, r, windows, months, capital=False, bootstrap=False, regime_cut=None):
    monthly = dict.fromkeys(months, 0)
    eq, bal = Draw(), Draw()
    margins = [Margin(l, 0.5) for l in (32, 100, 500, 1000)] if capital else []
    balance = streak = sequence = mae = mfe = 0
    results = array("d")
    regimes = Counter()

    def mark(t, v, q, phase):
        value = balance + v / 100
        eq.add(t, value)
        for account in margins:
            account.update(t, value, q, phase, balance)

    for a, z in windows:
        for trade in fast(b, signals(b, p, a, z), p, r, a, z, mark):
            v = trade.pnl / 100
            for account in margins:
                account.finish(v)
            balance += v
            bal.add(trade.end, balance)
            if regime_cut is not None:
                idx = find(b, trade.start)
                if idx > a:
                    prev = b[idx - 1]
                    bucket = "high" if prev[3] - prev[4] > regime_cut else "low"
                    regimes[bucket] += v
                    regimes[bucket + "_count"] += 1
            month = stamp(b[find(b, trade.end)][1]).strftime("%Y-%m")
            monthly[month] = monthly.get(month, 0) + v
            results.append(v)
            streak = streak + 1 if v < 0 else 0
            sequence = max(sequence, streak)
            mae = min(mae, trade.mae)
            mfe = max(mfe, trade.mfe)
        eq.add(b[z - 1][0], balance)
        bal.add(b[z - 1][0], balance)
    years = Counter()
    for m, v in monthly.items():
        years[m[:4]] += v
    full = [monthly[m] for m in months]
    wins = array("d", (v for v in results if v > 0))
    losses = array("d", (v for v in results if v < 0))
    profit = sum(wins)
    loss = -sum(losses)
    n = len(results)
    progress = getattr(b, "progress", None)
    stress = []
    if bootstrap and n:
        rng = random.Random(42)
        for _ in range(500):
            if progress:
                progress()
            curve = Draw()
            x = 0
            for j, i in enumerate(blocks(n, rng)):
                x += results[i]
                curve.add(j, x)
            stress.append((x, curve.dd))
    return dict(
        regimes=dict(regimes),
        net=balance,
        trades=n,
        win_rate=len(wins) / max(1, n),
        avg_win=profit / max(1, len(wins)),
        avg_loss=-loss / max(1, len(losses)),
        payoff=profit * len(losses) / (len(wins) * loss) if wins and loss else None,
        pf=profit / loss if loss else None,
        expectancy=balance / max(1, n),
        loss_run=sequence,
        monthly=monthly,
        annual={
            y: dict(
                net=v,
                complete=sum(m.startswith(y) for m in months) == 12,
                ratio=v / eq.dd if eq.dd else None,
            )
            for y, v in years.items()
        },
        average=st.mean(full),
        median=st.median(full),
        worst=min(full),
        positive=sum(v > 0 for v in full) / len(full),
        equity=vars(eq),
        balance=vars(bal),
        mae=mae / 100,
        mfe=mfe / 100,
        trade_share=max(wins, default=0) / (profit or 1),
        month_share=max([0] + full) / (sum(max(v, 0) for v in full) or 1),
        capital={x.lev: x.report(progress) for x in margins},
        bootstrap=(
            dict(net05=sorted(stress)[24][0], dd95=sorted(x[1] for x in stress)[474])
            if stress
            else None
        ),
    )


def find(b, t):
    lo, hi = 0, len(b)
    while lo < hi:
        k = (lo + hi) // 2
        if b[k][0] < t:
            lo = k + 1
        else:
            hi = k
    return lo
