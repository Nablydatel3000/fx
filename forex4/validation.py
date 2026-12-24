"""Chronological folds with train/calibration/validation and outcome purging."""

from dataclasses import dataclass
import numpy as np


@dataclass(frozen=True)
class Fold:
    train: np.ndarray
    calibration: np.ndarray
    test: np.ndarray
    cutoff: int


def folds(
    times,
    available,
    train_minutes,
    calibration_minutes,
    test_minutes,
    step_minutes=None,
):
    times = np.asarray(times)
    available = np.asarray(available)
    if len(times) != len(available) or np.any(np.diff(times) <= 0):
        raise ValueError("chronology")
    if min(train_minutes, calibration_minutes, test_minutes) <= 0:
        raise ValueError("periods")
    step = test_minutes if step_minutes is None else step_minutes
    if step < test_minutes:
        raise ValueError("overlapping tests")
    if not len(times):
        return
    cutoff = int(times[0]) + train_minutes + calibration_minutes
    while cutoff + test_minutes <= int(times[-1]) + 1:
        start = cutoff - calibration_minutes - train_minutes
        split = cutoff - calibration_minutes
        train = np.flatnonzero((times >= start) & (times < split) & (available < split))
        calibration = np.flatnonzero(
            (times >= split) & (times < cutoff) & (available < cutoff)
        )
        test = np.flatnonzero((times >= cutoff) & (times < cutoff + test_minutes))
        yield Fold(train, calibration, test, cutoff)
        cutoff += step


def logloss(y, p):
    p = np.clip(p, 1e-8, 1 - 1e-8)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def block_bootstrap(values, repeats=500, seed=41):
    values = np.asarray(values, dtype=float)
    if not len(values):
        raise ValueError("empty sample")
    rng = np.random.default_rng(seed)
    n = len(values)
    block = max(1, round(n ** (1 / 3)))
    sums = []
    drawdowns = []
    for _ in range(repeats):
        starts = rng.integers(0, n, size=(n + block - 1) // block)
        indices = ((starts[:, None] + np.arange(block)) % n).ravel()[:n]
        equity = np.r_[0, np.cumsum(values[indices])]
        sums.append(equity[-1])
        drawdowns.append(np.max(np.maximum.accumulate(equity) - equity))
    return dict(
        net05=float(np.quantile(sums, 0.05)),
        drawdown95=float(np.quantile(drawdowns, 0.95)),
        ruin_probability=float(np.mean(np.asarray(drawdowns) >= 1000)),
        note="trade blocks, 1000 cents drawdown proxy only; account replay required",
    )
