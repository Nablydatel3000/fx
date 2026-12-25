"""Day-cluster HAC inference, block bootstrap and explicit support checks."""

import numpy as np
from scipy.stats import t as student_t


def inference(values, days, total_days, bandwidth=5):
    values = np.asarray(values, dtype=float)
    days = np.asarray(days, dtype=int)
    if not len(values):
        return dict(n=0, days=0, mean=None, se=None, pvalue=1.0, interval=None)
    counts = np.bincount(days, minlength=total_days)
    sums = np.bincount(days, weights=values, minlength=total_days)
    mean = float(values.mean())
    residual = sums - mean * counts
    variance = float(residual @ residual)
    for lag in range(1, bandwidth + 1):
        variance += (
            2 * (1 - lag / (bandwidth + 1)) * float(residual[lag:] @ residual[:-lag])
        )
    se = np.sqrt(max(0, variance)) / len(values)
    active = int((counts > 0).sum())
    df = max(1, active // (bandwidth + 1) - 1)
    supported = len(values) >= 200 and active >= 60 and se > 0
    p = float(student_t.sf(mean / se, df)) if supported else 1.0
    critical = float(student_t.ppf(0.975, df))
    return dict(
        n=len(values),
        days=active,
        mean=mean,
        se=float(se),
        pvalue=p,
        interval=[mean - critical * se, mean + critical * se],
        supported=bool(supported),
        df=df,
    )


def block_bootstrap(values, days, total_days, repeats=999, block=5, seed=41):
    values = np.asarray(values)
    n = np.bincount(days, minlength=total_days)
    s = np.bincount(days, weights=values, minlength=total_days)
    rng = np.random.default_rng(seed)
    means = []
    for _ in range(repeats):
        starts = rng.integers(0, total_days, size=(total_days + block - 1) // block)
        index = ((starts[:, None] + np.arange(block)) % total_days).ravel()[:total_days]
        count = n[index].sum()
        if count:
            means.append(s[index].sum() / count)
    return dict(
        interval=np.quantile(means, [0.025, 0.975]).tolist(),
        block_days=block,
        repeats=len(means),
        seed=seed,
    )


def holm_adjust(pvalues):
    p = np.asarray(pvalues)
    order = np.argsort(p)
    out = np.empty(len(p))
    maximum = 0.0
    for rank, i in enumerate(order):
        maximum = max(maximum, float(p[i]) * (len(p) - rank))
        out[i] = min(1.0, maximum)
    return out
