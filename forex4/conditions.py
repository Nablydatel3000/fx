"""Bounded training-only conditional rate audit for 30..150 net points."""

import sys, json
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "forex_longterm"))
from market import load
from fxpro_audit import EXPECTED
from features import generate, Regimes, smc_signals
from first_passage import label
from statistics_fx import conditional


def run(path, out):
    b, meta = load(path, "Europe/Helsinki", "FxPro")
    if meta["sha256"] != EXPECTED:
        raise ValueError("archive")
    cutoff = b[720][0] + 21 * 1440
    indices = []
    for i in range(720, len(b), 120):
        if b[i][0] + 240 >= cutoff:
            break
        indices.append(i)
    rows = list(generate(b, indices))
    X = np.asarray([x for i, x in rows])
    regime = Regimes().fit(X).transform(X)
    smc = smc_signals(X).sum(axis=1)
    outcomes = []
    groups = []
    for j, (i, x) in enumerate(rows):
        for side in (-1, 1):
            for points in (30, 50, 75, 100, 150):
                for horizon in (5, 15, 30, 60, 120, 240):
                    outcomes.append(label(b, i, side, points, horizon, 8, 2, 5, 5))
                    agreement = int(np.sign(smc[j]) * side)
                    groups.append(
                        f"{side}/{points}/{horizon}/regime{regime[j]}/SMC{agreement}/hour{b[i][1]//60%24}"
                    )
    report = dict(
        status="training-only descriptive rates; no candidates",
        archive=meta["sha256"],
        cutoff_utc_minute=cutoff,
        samples=len(rows),
        labels=len(outcomes),
        costs=dict(commission=8, slip=2, swap_buy=5, swap_sell=5, confirmed=False),
        rates=conditional(outcomes, groups, cutoff),
    )
    Path(out).write_text(json.dumps(report, indent=2))
    print(
        json.dumps(
            dict(
                samples=len(rows),
                labels=len(outcomes),
                groups=len(report["rates"]),
                minimum_group_size=min(
                    x["opportunities"] for x in report["rates"].values()
                ),
            )
        )
    )


if __name__ == "__main__":
    run(*sys.argv[1:])
