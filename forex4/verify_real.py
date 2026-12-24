"""Predefined execution regression, not strategy selection."""

import sys, json
from pathlib import Path
from dataclasses import replace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "forex_longterm"))
from market import load, Config, signals
from fxpro_audit import EXPECTED
from broker import Broker
from execution import reference, fast


def collect(engine, b, events, p, r, z):
    gen = engine(b, events, p, r, 0, z)
    rows = []
    while True:
        try:
            rows.append(next(gen))
        except StopIteration as done:
            return rows, done.value


def run(path, out):
    b, meta = load(path, "Europe/Helsinki", "FxPro")
    if meta["sha256"] != EXPECTED:
        raise ValueError("archive")
    p = Config(
        family="momentum",
        tf=5,
        n=20,
        k=50,
        sl=100,
        rr=2,
        model="C",
        carry=True,
        width=24,
        once=False,
    )
    z = 90720
    events = list(signals(b, p, 0, z))
    result = []
    for lev in (100, 200, 500):
        for spread in (None, 14, 18, 20, 25):
            r = Broker(leverage=lev, fixed_spread=spread, daily_target=50)
            a, book = collect(reference, b, events, p, r, z)
            c, second = collect(fast, b, events, p, r, z)
            if a != c or (book.balance, book.targets, book.reason) != (
                second.balance,
                second.targets,
                second.reason,
            ):
                raise ValueError("mismatch")
            result.append(
                dict(
                    leverage=lev,
                    spread=spread,
                    trades=len(a),
                    balance_cents=book.balance,
                    target_days=book.targets,
                    drawdown_cents=book.drawdown,
                    minimum_equity_cents=book.minimum,
                    reason=book.reason,
                )
            )
    Path(out).write_text(
        json.dumps(
            dict(
                status="execution regression only",
                signals=len(events),
                rows=z,
                scenarios=result,
            ),
            indent=2,
        )
    )
    print(json.dumps(result))


if __name__ == "__main__":
    run(*sys.argv[1:])
