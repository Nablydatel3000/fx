"""Synthetic load only. No strategy search."""

import tempfile, time, json, resource
from pathlib import Path
from datetime import datetime, timedelta
from runner import memory
from market import load, Config, Cost
from analysis_fx import evaluate


def bench():
    start = time.monotonic()
    print("imports", memory(), flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "synthetic.csv"
        base = datetime(2024, 5, 1)
        with path.open("w") as f:
            f.write("DATE,TIME,OPEN,HIGH,LOW,CLOSE,TICKVOL,VOL,SPREAD\n")
            for i in range(999505):
                t = base + timedelta(minutes=i)
                f.write(f"{t:%Y.%m.%d,%H:%M}:00,1,1.005,0.994,1.002,1,0,14\n")
        b, _ = load(path, "UTC", "synthetic")
        print("loaded", len(b), memory(), flush=True)
        result = evaluate(
            b,
            Config(family="wick", tf=1, width=24, once=False, k=10),
            Cost(),
            [(0, len(b))],
            ["2024-05"],
        )
        print("pass", result["trades"], memory(), time.monotonic() - start)


if __name__ == "__main__":
    bench()
