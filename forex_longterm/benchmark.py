"""Bounded real-data resource probe. Never calls discovery, SMTP or production state."""

import csv, json, os, signal, sys, tempfile, time
from pathlib import Path
from dataclasses import replace
from itertools import product
import runner
from research import BASE, Config, Cost, FIELDS, calendar_split, compare
from market import load, digest
from analysis_fx import evaluate
from fxpro_audit import EXPECTED


def queue():
    return [
        Config(
            family=FIELDS["family"][i % 11],
            tf=tf,
            model="ABCDEFG"[(i + i // 7) % 7],
            width=(1, 3, 6, 24)[i // 7],
            start=(i * 5) % 24,
            days=(31, 85, 127, 62)[i // 7],
            k=(10, 30, 50, 100)[i // 7],
            n=(5, 10, 20, 40)[i // 7],
            once=bool(i % 2),
            trail=FIELDS["trail"][i % 7],
            sl=FIELDS["sl"][i % 5],
            rr=2 + i % 2,
            carry=bool(i % 2),
        )
        for i, tf in enumerate(FIELDS["tf"] * 4)
    ]


def main(path, home, strict):
    cg = Path("/sys/fs/cgroup") / Path("/proc/self/cgroup").read_text().strip().split(
        "::"
    )[-1].lstrip("/")
    limits = {
        k: (cg / k).read_text().strip()
        for k in ("cpu.max", "memory.max", "memory.swap.max")
    }
    print(json.dumps(dict(limits=limits, nice=os.nice(0), strict=strict)), flush=True)
    if strict:
        runner.validate_limits()
        os.environ["FX_SERVICE"] = "1"
    started = last = time.monotonic()
    cpu = time.process_time()

    def tick():
        if runner.STOP:
            raise InterruptedError
        runner.guard(home)

    def log(stage, **extra):
        nonlocal last, cpu
        tick()
        now = time.monotonic()
        usage = time.process_time()
        print(
            json.dumps(
                dict(
                    stage=stage,
                    elapsed=now - started,
                    wall=now - last,
                    cpu=usage - cpu,
                    process_cpu=usage,
                    group_cpu_us=int((cg / "cpu.stat").read_text().split()[1]),
                    **runner.memory(),
                    **extra
                )
            ),
            flush=True,
        )
        last, cpu = now, usage

    log("imports")
    if digest(path) != EXPECTED:
        raise ValueError("archive hash")
    bars, passport = load(path, "Europe/Helsinki", "FxPro", tick)
    if len(bars) != 999505 or passport["sha256"] != EXPECTED:
        raise ValueError("archive")
    b = runner.CheckedSeries(bars, home)
    log("load", rows=len(b))
    period = calendar_split(b)
    lo, hi = period(0, 12)[0][0]
    ranges = sorted(b[i][3] - b[i][4] for i in range(lo, hi))
    cut = ranges[len(ranges) // 2]
    del ranges
    log("prepare", train_rows=hi - lo)
    n = compare(b, Config(), 0, len(b))
    if n != 564:
        raise ValueError("control mismatch")
    log("control", trades=n)
    db, handle = runner.connect(home, "isolated-benchmark")
    file = home / "state.sqlite"
    initial = file.stat().st_size
    seeds = queue()
    runner.pipeline(db, b, period, cut, tick, seeds, benchmark=True)
    data = [json.loads(row[0]) for row in db.execute("select body from results")]
    if len(data) != 28:
        raise ValueError("queue size")
    log(
        "train",
        jobs=len(data),
        trades=sum(x["train"]["trades"] for x in data),
        active=sum(x["train"]["trades"] > 0 for x in data),
        db_start=initial,
        db_end=file.stat().st_size,
        db_payload=db.execute("select sum(length(body)) from results").fetchone()[0],
    )
    stress = [
        replace(BASE, spread=s, slip=l)
        for s, l in product((None, 14, 18, 20, 25), (0, 2, 5, 10))
    ]
    stress.extend([replace(BASE, skip=7), Cost(12, 10, 10, 20, 25, 5)])
    probe = Config(
        family="momentum", tf=15, n=10, k=30, model="G", width=24, once=False
    )
    for r in stress:
        tick()
        evaluate(b, probe, r, *period(12, 32))
    log("stress", jobs=len(stress))
    m = evaluate(b, probe, BASE, *period(0, 32), capital=True, bootstrap=True)
    if len(m["capital"]) != 4 or not m["bootstrap"]:
        raise ValueError("capital")
    log(
        "capital",
        trades=m["trades"],
        accounts=sum(len(x["accounts"]) for x in m["capital"].values()),
    )
    # Exercise nonempty serialization without promoting any actual hypothesis.
    runner.save(
        db,
        28,
        dict(
            id="fixture",
            config={},
            tests=0,
            stage=7,
            score=0,
            status="EXPORT TEST ONLY",
            capital=m["capital"],
        ),
    )
    report = json.loads(runner.report(db, home, started))
    with open(home / "candidates.csv") as f:
        if (
            len(list(csv.reader(f))) != 2
            or len(json.loads((home / "candidates.json").read_text())) != 1
            or report["unique"] != 29
        ):
            raise ValueError("export")
    if db.execute("pragma integrity_check").fetchone()[0] != "ok":
        raise ValueError("database")
    db.close()
    handle.close()
    log(
        "export",
        key=runner.identity(passport)[1],
        bytes=sum(x.stat().st_size for x in home.iterdir()),
    )


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, runner.stop)
    with tempfile.TemporaryDirectory() as tmp:
        main(sys.argv[1], Path(tmp), "--strict" in sys.argv)
