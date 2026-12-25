"""Finite preregistered monthly-stability study on the entire supplied archive."""

import sys, json, time, signal, hashlib, resource
from pathlib import Path
from dataclasses import asdict, replace
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "forex_longterm"))
from market import load, signals, rules
from fxpro_audit import EXPECTED
from broker import Broker
from strategy import Strategy
from execution import reference, fast
from economics import Window, differential
from monthly_metrics import summary, calendar_months, stability, profit
from storage import Store, identity, atomic_json

STOP = False
QUALITY = Broker(deposit=1000000, leverage=200, daily_target=None)


def check():
    if STOP:
        raise InterruptedError("completed candidates retained")


def stop(*_):
    global STOP
    STOP = True


def plan():
    out = []
    for j, family in enumerate(rules):
        for v in (0, 1):
            p = Strategy(
                family=family,
                tf=(15, 30)[v],
                n=(10, 20)[v],
                k=(30, 60)[v],
                sl=(100, 200)[v],
                rr=2 + (j + v) % 4,
                trail=(100, 0, 75)[(j + v) % 3],
                model=("A", "C")[v],
                hold=(120, 240)[v],
            )
            out.append(
                dict(id=f"{family}-{v}", kind="technical_smc", strategy=asdict(p))
            )
    for j, start in enumerate((0, 8, 16)):
        p = Strategy(
            family=("momentum", "breakout", "mean")[j],
            tf=15,
            n=10,
            k=30,
            sl=150,
            rr=(3, 4, 2)[j],
            trail=(100, 100, 0)[j],
            start=start,
            width=8,
            model="A",
            hold=120,
            trail2_distance=30 if j == 1 else None,
        )
        out.append(dict(id=f"session-{start}", kind="session", strategy=asdict(p)))
    for regime in ("high", "low"):
        p = Strategy(family="momentum", tf=15, n=10, k=30, sl=150, rr=3, trail=100)
        out.append(
            dict(
                id=f"regime-{regime}", kind="regime", regime=regime, strategy=asdict(p)
            )
        )
    for name, parts in [
        ("trend-mean", ["momentum-0", "mean-0"]),
        ("break-sweep", ["breakout-0", "sweep-0"]),
        ("pull-wick", ["pullback-0", "wick-0"]),
    ]:
        out.append(
            dict(
                id=f"union-{name}",
                kind="combination",
                parts=parts,
                strategy=asdict(Strategy(sl=150, rr=3, trail=100)),
            )
        )
    return out


def combine(sources):
    rows = {}
    for source in sources:
        for i, d in source:
            i, d = int(i), int(d)
            if i in rows and rows[i] != d:
                rows[i] = 0
            else:
                rows.setdefault(i, d)
    return [(i, d) for i, d in sorted(rows.items()) if d]


def regime_gate(b, i, side, kind):
    if i < 61:
        return False
    prior = [b[k] for k in range(i - 61, i)]
    if any(right[0] != left[0] + 1 for left, right in zip(prior, prior[1:])):
        return False
    avg = sum(x[3] - x[4] for x in prior[:-1]) / 60
    high = prior[-1][3] - prior[-1][4] > avg
    trend = (prior[-1][5] - prior[0][5]) * side > 0
    return trend and high == (kind == "high")


def collect(engine, b, events, p, r):
    it = engine(b, events, p, r)
    out = []
    while True:
        try:
            out.append(next(it))
        except StopIteration as done:
            return out, done.value


def period_start(name):
    from market import minute

    return minute(name + "-01")


def selections(candidates, records, cutoff, mode):
    # Only already observable month-end snapshots enter selection. No global P&L,
    # drawdown or final ranking can affect this decision.
    names = calendar_months(
        period_start(cutoff) - 210 * 1440, period_start(cutoff) - 1
    )[-6:]

    def score(spec):
        m = records[spec["id"]]["monthly_cents"]
        values = [m[name] for name in names]
        pos = sum(v > 0 for v in values)
        net = sum(values)
        return (
            (pos, net, min(values)) if mode == "stability" else (net, pos, min(values))
        )

    return max(candidates, key=score), names


def run(path, directory):
    check()
    started = time.monotonic()
    b, passport = load(path, "Europe/Helsinki", "FxPro", check)
    if passport["sha256"] != EXPECTED or len(b) != 999505:
        raise ValueError("archive")
    specs = plan()
    code = hashlib.sha256(
        b"".join(p.read_bytes() for p in sorted(Path(__file__).parent.glob("*.py")))
    ).hexdigest()
    manifest = dict(
        mode="monthly-positive-full-calendar-months",
        code=code,
        archive=passport["sha256"],
        plan=specs,
        quality=asdict(QUALITY),
        initial_train="2024-05..2024-10",
        lookback_months=6,
        no_daily_target=True,
        ml="not used because improvement not established",
    )
    directory = Path(directory)
    store = Store(directory, manifest)
    raw = {}
    records = {}
    full_trades = {}
    try:
        for spec in specs:
            check()
            key = spec["id"]
            p = Strategy(**spec["strategy"])
            cached = store.get("candidate:" + key)
            signal_file = directory / (key + "-signals.npz")
            ledger_file = directory / (key + "-trades.json")
            if cached:
                if (
                    identity(json.loads(ledger_file.read_text()))
                    != cached["ledger_hash"]
                ):
                    raise ValueError("ledger cache")
                if (
                    hashlib.sha256(signal_file.read_bytes()).hexdigest()
                    != cached["signals_hash"]
                ):
                    raise ValueError("signal cache")
                with np.load(signal_file, allow_pickle=False) as data:
                    events = list(zip(data["indices"].tolist(), data["sides"].tolist()))
                metrics = cached["metrics"]
            else:
                if spec["kind"] == "combination":
                    events = combine([raw[name] for name in spec["parts"]])
                else:
                    events = list(signals(b, p, 0, len(b)))
                    if spec["kind"] == "regime":
                        events = [
                            (i, d)
                            for i, d in events
                            if regime_gate(b, i, d, spec["regime"])
                        ]
                np.savez(
                    signal_file,
                    indices=np.array([i for i, d in events], dtype=np.int32),
                    sides=np.array([d for i, d in events], dtype=np.int8),
                )
                left, book = collect(reference, b, events, p, QUALITY)
                trades, other = collect(fast, b, events, p, QUALITY)
                if left != trades or vars(book) != vars(other):
                    raise ValueError("monthly execution mismatch " + key)
                if book.stopped:
                    raise ValueError("quality capital insufficient")
                metrics = summary(b, trades, book, b[0][1], b[-1][1])
                atomic_json(ledger_file, [tr._asdict() for tr in trades])
                store.artifact(
                    "candidate:" + key,
                    dict(
                        spec=spec,
                        metrics=metrics,
                        ledger_hash=identity([tr._asdict() for tr in trades]),
                        signals_hash=hashlib.sha256(
                            signal_file.read_bytes()
                        ).hexdigest(),
                    ),
                )
            raw[key] = events
            records[key] = metrics
            print(
                json.dumps(
                    dict(
                        candidate=key,
                        net=metrics["net_cents"],
                        positive=metrics["positive_full_months"],
                        full=metrics["full_months"],
                        trades=metrics["trades"],
                    )
                ),
                flush=True,
            )
        server = np.fromiter((row[1] for row in b), dtype=np.int64, count=len(b))
        months = calendar_months(period_start("2024-11"), b[-1][1])
        oos = []
        selection_log = {}
        oos_records = {}
        for mode in ("stability", "profit"):
            windows = []
            log = []
            for pos, name in enumerate(months):
                check()
                a = int(np.searchsorted(server, period_start(name)))
                z = (
                    int(np.searchsorted(server, period_start(months[pos + 1])))
                    if pos + 1 < len(months)
                    else len(b)
                )
                best, lookback = selections(specs, records, name, mode)
                events = tuple((i, d) for i, d in raw[best["id"]] if a <= i < z)
                windows.append(Window(a, z, events, Strategy(**best["strategy"]), a))
                log.append(
                    dict(month=name, selected=best["id"], training_months=lookback)
                )
            selection_log[mode] = log
            for scenario, r in (
                [("base", QUALITY)]
                + [
                    (f"spread{s}", replace(QUALITY, fixed_spread=s))
                    for s in (14, 18, 20, 25)
                ]
                + [
                    (
                        "minimal",
                        replace(QUALITY, commission=0, slip=0, swap_buy=0, swap_sell=0),
                    )
                ]
            ):
                check()
                artifact = f"oos:{mode}:{scenario}"
                cached = store.get(artifact)
                if cached:
                    row = cached
                else:
                    trades, book, _ = differential(b, windows, r)
                    if book.stopped:
                        raise ValueError("quality capital insufficient")
                    metrics = summary(b, trades, book, b[windows[0].start][1], b[-1][1])
                    filename = f"{mode}-{scenario}-oos-trades.json"
                    atomic_json(directory / filename, [x._asdict() for x in trades])
                    row = dict(
                        mode=mode, scenario=scenario, metrics=metrics, ledger=filename
                    )
                    if scenario == "base":
                        # Fixed path becomes executable with the measured historical requirement.
                        minimum = metrics["required_capital_cents"]
                        lower = replace(r, deposit=max(1, minimum))
                        proof, proof_book, _ = differential(b, windows, lower)
                        if proof != trades or proof_book.stopped:
                            raise ValueError("historical capital check")
                        small, small_book, _ = differential(
                            b, windows, replace(r, deposit=1000)
                        )
                        row["ten_dollar_account"] = summary(
                            b, small, small_book, b[windows[0].start][1], b[-1][1]
                        )
                        row["historical_capital_verified_cents"] = minimum
                    store.artifact(artifact, row)
                oos.append(row)
                print(
                    json.dumps(
                        dict(
                            track=mode,
                            scenario=scenario,
                            net=row["metrics"]["net_cents"],
                            positive=row["metrics"]["positive_full_months"],
                            full=row["metrics"]["full_months"],
                        )
                    ),
                    flush=True,
                )
        stable = sorted(specs, key=lambda s: stability(records[s["id"]]), reverse=True)
        profitable = sorted(specs, key=lambda s: profit(records[s["id"]]), reverse=True)
        # Retain complementary descriptions. This diagnostic uses full history and
        # is explicitly excluded from all OOS selection and claims of validation.
        complements = []
        full_months = [
            m for m, v in next(iter(records.values()))["complete_months"].items() if v
        ]
        for j, left in enumerate(specs):
            for right in specs[j + 1 :]:
                x = np.array(
                    [records[left["id"]]["monthly_cents"][m] for m in full_months]
                )
                y = np.array(
                    [records[right["id"]]["monthly_cents"][m] for m in full_months]
                )
                rescued = int(
                    np.sum(((x <= 0) & (x + y > 0)) | ((y <= 0) & (x + y > 0)))
                )
                if rescued:
                    complements.append(
                        dict(
                            left=left["id"],
                            right=right["id"],
                            rescued_months=rescued,
                            combined_positive_months=int(np.sum(x + y > 0)),
                            correlation=(
                                float(np.corrcoef(x, y)[0, 1])
                                if x.std() and y.std()
                                else None
                            ),
                            status="retained hypothesis, arithmetic sum of independent paths; not executable portfolio validation",
                        )
                    )
        complements.sort(
            key=lambda c: (c["combined_positive_months"], c["rescued_months"]),
            reverse=True,
        )
        report = dict(
            manifest=manifest,
            passport=passport,
            static_candidates=[dict(spec=s, metrics=records[s["id"]]) for s in specs],
            stability_ranking=[s["id"] for s in stable],
            profit_ranking=[s["id"] for s in profitable],
            walk_forward=oos,
            selections=selection_log,
            complements=complements,
            runtime=dict(
                seconds=time.monotonic() - started,
                cpu_seconds=time.process_time(),
                peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            ),
            status="finite discovery study; independent validation pending",
        )
        atomic_json(directory / "report.json", report)
        return report
    finally:
        store.close()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    if len(sys.argv) != 3:
        raise SystemExit("monthly_research.py archive.zip new-private-directory")
    run(sys.argv[1], sys.argv[2])
