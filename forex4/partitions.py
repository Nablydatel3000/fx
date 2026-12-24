"""Nested economic tuning partitions that cannot contain outer-test observations."""

import numpy as np


def economic_partition(t, available, valid, train, cutoff):
    if len(train) < 100:
        raise ValueError("training sample")
    calibration_start = t[train[int(0.60 * len(train))]]
    assess_start = t[train[int(0.80 * len(train))]]
    train_end = cutoff - 7 * 1440
    if not calibration_start < assess_start < train_end:
        raise ValueError("inner chronology")
    inner = train[
        (t[train] < calibration_start) & (available[train] < calibration_start)
    ]
    calibration = train[
        (t[train] >= calibration_start)
        & (t[train] < assess_start)
        & (available[train] < assess_start)
    ]
    # All available entry features, not only rows with a future-known label.
    assess = np.flatnonzero((t >= assess_start) & (t < train_end))
    if min(len(inner), len(calibration), len(assess)) < 50:
        raise ValueError("inner sample")
    return inner, calibration, assess, int(assess_start), int(train_end)
