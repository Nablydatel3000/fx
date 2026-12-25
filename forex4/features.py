"""Bounded multi-timeframe state. Entry i can see only bars preceding i."""

from collections import deque
import numpy as np

TIMEFRAMES = (1, 5, 15, 30, 60, 240)
BASIC = (
    "return",
    "range",
    "body",
    "upper_wick",
    "lower_wick",
    "trend",
    "volatility",
    "breakout",
    "sweep",
    "fvg",
)
NAMES = ("hour_sin", "hour_cos", "weekday_sin", "weekday_cos") + tuple(
    f"{tf}_{name}" for tf in TIMEFRAMES for name in BASIC
)


class Frame:
    def __init__(self, tf):
        self.tf = tf
        self.history = deque(maxlen=21)
        self.pending = []

    def consume(self, row, continuous):
        t, m, o, h, l, c, s = row
        if not continuous:
            self.pending = []
        if m % self.tf == 0:
            self.pending = [o, h, l, c, t, 1]
        elif self.pending:
            self.pending[1] = max(h, self.pending[1])
            self.pending[2] = min(l, self.pending[2])
            self.pending[3] = c
            self.pending[5] += 1
        if self.pending and self.pending[5] == self.tf:
            self.history.append(tuple(self.pending[:5]))
            self.pending = []

    def value(self):
        q = self.history
        if len(q) < 3:
            return [float("nan")] * len(BASIC)
        o, h, l, c, t = q[-1]
        old = list(q)[:-1]
        top = max(x[1] for x in old)
        bottom = min(x[2] for x in old)
        upper = h - max(c, o)
        lower = min(c, o) - l
        volatility = sum(x[1] - x[2] for x in old) / len(old)
        # SMC proxies use prior, already confirmed ranges, no future pivots.
        breakout = int(c > top) - int(c < bottom)
        sweep = int(l < bottom and c > bottom) - int(h > top and c < top)
        fvg = int(l > q[-3][1]) - int(h < q[-3][2])
        return [
            c - q[-2][3],
            h - l,
            c - o,
            upper,
            lower,
            c - old[0][3],
            volatility,
            breakout,
            sweep,
            fvg,
        ]


def generate(bars, indices=None):
    """All prior completed bars retained across gaps; incomplete bars discarded.

    Higher TF bars may span trading sessions only when all their minutes exist.
    Stored historical values are observable even across a weekend.
    """
    frames = [Frame(t) for t in TIMEFRAMES]
    selected = iter(range(len(bars))) if indices is None else iter(indices)
    wanted = next(selected, None)
    prev = None
    for i, row in enumerate(bars):
        if wanted is None:
            return
        if i == wanted:
            m = row[1]
            hour = (m % 1440) / 1440 * 2 * np.pi
            week = ((m // 1440 + 3) % 7) / 7 * 2 * np.pi
            x = np.array(
                [np.sin(hour), np.cos(hour), np.sin(week), np.cos(week)]
                + [v for f in frames for v in f.value()],
                dtype=np.float32,
            )
            yield i, x
            wanted = next(selected, None)
            if wanted is not None and wanted <= i:
                raise ValueError("indices must increase")
        continuous = prev == (row[0] - 1, row[1] - 1)
        for frame in frames:
            frame.consume(row, continuous)
        prev = row[:2]


class Regimes:
    def fit(self, X):
        v = np.asarray(X)[:, NAMES.index("15_volatility")]
        v = v[np.isfinite(v)]
        if len(v) < 10:
            raise ValueError("regime training sample")
        self.thresholds = np.quantile(v, [1 / 3, 2 / 3])
        return self

    def transform(self, X):
        v = np.asarray(X)[:, NAMES.index("15_volatility")]
        return np.where(np.isfinite(v), np.searchsorted(self.thresholds, v), -1)


def smc_signals(X):
    x = np.asarray(X)
    sweep = x[:, NAMES.index("15_sweep")]
    gap = x[:, NAMES.index("5_fvg")]
    structure = x[:, NAMES.index("60_breakout")]

    # Missing histories mean abstention, never a zero-filled price signal.
    def clean(a):
        return np.nan_to_num(a, nan=0)

    return np.column_stack((clean(sweep), clean(gap), clean(structure))).astype(np.int8)
