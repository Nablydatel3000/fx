"""Bounded component verification on development history; no mass search CLI."""

import sys, os, json, time, signal, csv, hashlib, resource
from pathlib import Path
from dataclasses import replace, asdict
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "forex_longterm"))
from market import load, Config, stamp
from fxpro_audit import EXPECTED
from features import generate, Regimes, smc_signals, NAMES
from first_passage import label, Outcome
from learning import Models, Ensemble
from validation import folds, logloss, block_bootstrap
from statistics_fx import conditional, holm
from scipy.stats import binomtest
from optimize import optimize
from storage import Store, identity, atomic_json
from broker import Broker
from execution import reference, fast, replay

STOP = False


def stop(*_):
    global STOP
    STOP = True


def check():
    if STOP:
        raise InterruptedError("checkpoint retained")


def sample(bars, broker):
    # Explicit bounded component test. Only early 2024 development observations.
    indices = range(720, 90720, 15)
    x = []
    y = []
    times = []
    available = []
    events = []
    outcomes = []
    for i, vector in generate(bars, indices):
        check()
        outcome = label(
            bars,
            i,
            1,
            50,
            60,
            broker.commission,
            broker.slip,
            broker.swap_buy,
            broker.swap_sell,
        )
        if outcome.result in ("missing", "censored"):
            continue
        x.append(vector)
        y.append(int(outcome.result == "win"))
        times.append(bars[i][0])
        available.append(outcome.available_at)
        events.append(i)
        outcomes.append(outcome)
    return (
        np.asarray(x),
        np.asarray(y),
        np.asarray(times),
        np.asarray(available),
        np.asarray(events),
        outcomes,
    )


def run(path, directory, budget=6, broker_options=None):
    global STOP
    broker_options = {} if broker_options is None else dict(broker_options)
    broker_options.setdefault("daily_target", 50)
    if "leverage" in broker_options:
        raise ValueError("verification uses leverage scenarios 100,200,500")
    if broker_options.get("fixed_spread") is not None:
        raise ValueError(
            "smoke labels use historical spread; spread stress is verify_real.py"
        )
    Broker(**broker_options)
    check()
    b, passport = load(path, "Europe/Helsinki", "FxPro", check)
    if passport["sha256"] != EXPECTED or len(b) != 999505:
        raise ValueError("archive")
    code = hashlib.sha256(
        b"".join(p.read_bytes() for p in sorted(Path(__file__).parent.glob("*.py")))
    ).hexdigest()
    manifest = dict(
        archive=passport["sha256"],
        code=code,
        seed=41,
        mode="bounded-development-verification",
        budget=budget,
        broker_options=broker_options,
    )
    store = Store(directory, manifest)
    try:
        cache = store.get("dataset")
        cache_path = Path(directory) / "features.npz"
        outcomes_path = Path(directory) / "outcomes.json"

        def checksum(file):
            return hashlib.sha256(file.read_bytes()).hexdigest()

        if cache:
            if cache["arrays"] != checksum(cache_path) or cache["outcomes"] != checksum(
                outcomes_path
            ):
                raise ValueError("cache changed")
            with np.load(cache_path, allow_pickle=False) as arrays:
                X, y, t, available, indices = (
                    arrays[k] for k in ("X", "y", "t", "available", "indices")
                )
            outcomes = [Outcome(**row) for row in json.loads(outcomes_path.read_text())]
        else:
            X, y, t, available, indices, outcomes = sample(b, Broker(**broker_options))
            np.savez(cache_path, X=X, y=y, t=t, available=available, indices=indices)
            outcomes_path.write_text(json.dumps([asdict(x) for x in outcomes]))
            store.artifact(
                "dataset",
                dict(arrays=checksum(cache_path), outcomes=checksum(outcomes_path)),
            )
        utc = np.fromiter((row[0] for row in b), dtype=np.int64, count=len(b))
        report = dict(
            manifest=manifest,
            rows=len(X),
            first=str(stamp(t[0])),
            last=str(stamp(t[-1])),
            folds=[],
            warnings=[
                "no independent new-data test",
                "broker scenarios unconfirmed",
                "sampled entries every 15 observed rows; no trade count limit",
                "no VPS access",
                "not a strategy approval",
            ],
        )
        for k, fold in enumerate(folds(t, available, 21 * 1440, 7 * 1440, 7 * 1440)):
            check()
            key = f"fold:{k}"
            cached = store.get(key)
            if cached:
                if (
                    checksum(Path(directory) / cached["predictions"])
                    != cached["predictions_sha256"]
                ):
                    raise ValueError("predictions changed")
                report["folds"].append(cached)
                continue
            train, cal, test = fold.train, fold.calibration, fold.test
            if min(len(train), len(cal), len(test)) < 100:
                continue
            # Nested chronological tuning, entirely within outer training.
            boundary = t[train[int(0.7 * len(train))]]
            inner = train[(t[train] < boundary) & (available[train] < boundary)]
            assess = train[t[train] >= boundary]

            def objective(config):
                check()
                model = Models(
                    depth=config["depth"], iterations=config["iterations"]
                ).fit(X[inner], y[inner])
                p = model.probabilities(X[assess])[:, :2].mean(axis=1)
                return -logloss(y[assess], p), dict(
                    n=len(inner), assess=len(assess), fold=k
                )

            # Trial namespace prevents reuse across different training folds.
            class Trials:
                def trial(self, c):
                    return store.trial(dict(fold=k, **c))

                def save(self, c, s, body):
                    store.save(dict(fold=k, **c), s, body)

            config, optimization = optimize(
                Trials(),
                objective,
                dict(depth=[1, 2, 3], iterations=[8, 16, 32]),
                budget=budget,
            )
            model = Models(**config).fit(X[train], y[train])
            pc = model.probabilities(X[cal])
            pt = model.probabilities(X[test])
            ensemble = Ensemble().fit(pc, y[cal], model.regimes.transform(X[cal]))
            prediction = ensemble.predict(pt, model.regimes.transform(X[test]))
            prediction_file = Path(directory) / f"fold-{k}-predictions.csv"
            with prediction_file.open("w") as stream:
                writer = csv.writer(stream)
                writer.writerow(
                    [
                        "utc_minute",
                        "bar_index",
                        "probability",
                        "outcome",
                        "available_at",
                    ]
                )
                writer.writerows(
                    zip(
                        t[test].tolist(),
                        indices[test].tolist(),
                        prediction.tolist(),
                        y[test].tolist(),
                        available[test].tolist(),
                        strict=True,
                    )
                )
            baseline = (y[train].sum() + 1) / (len(train) + 2)
            pp = np.clip(prediction, 1e-8, 1 - 1e-8)
            loss = -y[test] * np.log(pp) - (1 - y[test]) * np.log(1 - pp)
            base_loss = -y[test] * np.log(baseline) - (1 - y[test]) * np.log(
                1 - baseline
            )
            days = np.unique(t[test] // 1440)
            daily = [
                float(
                    np.mean(
                        base_loss[t[test] // 1440 == day] - loss[t[test] // 1440 == day]
                    )
                )
                for day in days
            ]
            pvalue = float(
                binomtest(
                    sum(v > 0 for v in daily), len(daily), 0.5, alternative="greater"
                ).pvalue
            )
            chosen = [
                (int(indices[test[j]]), 1)
                for j in range(len(test))
                if prediction[j] >= 0.6
            ]
            a = int(indices[test[0]])
            end_time = fold.cutoff + 7 * 1440
            z = int(np.searchsorted(utc, end_time))
            p = Config(
                tf=1,
                once=False,
                width=24,
                carry=False,
                sl=100,
                rr=2,
                trail=100,
                model="C",
            )
            results = {}
            # No parameter selection by test-period trading results.
            for leverage in (100, 200, 500):
                r = Broker(leverage=leverage, **broker_options)

                # Slice not required; events use absolute indices, boundary is explicit.
                def collect(engine):
                    gen = engine(b, chosen, p, r, a, z)
                    tr = []
                    while True:
                        try:
                            tr.append(next(gen))
                        except StopIteration as done:
                            return tr, done.value

                left, lb = collect(reference)
                right, rb = collect(fast)
                if left != right or (lb.balance, lb.targets, lb.reason) != (
                    rb.balance,
                    rb.targets,
                    rb.reason,
                ):
                    raise ValueError("execution mismatch")
                monthly = {}
                for at in range(fold.cutoff, fold.cutoff + 7 * 1440, 60):
                    local = stamp(at).astimezone(
                        __import__("zoneinfo").ZoneInfo("Europe/Helsinki")
                    )
                    monthly.setdefault(local.strftime("%Y-%m"), 0)
                for tr in left:
                    month = stamp(b[np.searchsorted(utc, tr.end)][1]).strftime("%Y-%m")
                    monthly[month] = monthly.get(month, 0) + tr.pnl
                results[str(leverage)] = dict(
                    trades=len(left),
                    balance_cents=lb.balance,
                    net_cents=lb.balance - 1000,
                    target_days=lb.targets,
                    stop_reason=lb.reason,
                    monthly_cents=monthly,
                    minimum_equity_cents=lb.minimum,
                    drawdown_cents=lb.drawdown,
                    max_margin_cents=lb.max_margin,
                    minimum_margin_level=lb.min_level,
                    bootstrap=(
                        block_bootstrap([tr.pnl for tr in left]) if left else None
                    ),
                )
                # Private complete record for reproducibility.
                private = Path(directory) / f"fold-{k}-{leverage}.json"
                atomic_json(private, [tr._asdict() for tr in left])
            row = dict(
                predictions=prediction_file.name,
                predictions_sha256=checksum(prediction_file),
                daily_sign_pvalue=pvalue,
                fold=k,
                train=len(train),
                calibration=len(cal),
                test=len(test),
                config=config,
                optimization=optimization,
                threshold=0.6,
                weights=ensemble.weights.tolist(),
                selected=len(chosen),
                logloss=logloss(y[test], prediction),
                baseline_logloss=logloss(
                    y[test], np.full(len(test), (y[train].sum() + 1) / (len(train) + 2))
                ),
                accounts=results,
            )
            store.artifact(key, row)
            report["folds"].append(row)
            print(
                json.dumps(dict(fold=k, selected=len(chosen), accounts=results)),
                flush=True,
            )
        development_regimes = Regimes().fit(X[:1000]).transform(X[:1000])
        report["training_probabilities"] = conditional(
            outcomes[:1000], development_regimes, int(t[1000])
        )
        report["runtime"] = dict(
            peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            cpu_seconds=time.process_time(),
        )
        report["holm_accepted_folds"] = holm(
            [row["daily_sign_pvalue"] for row in report["folds"]]
        )
        report["status"] = "component verification only, no final candidates"
        atomic_json(Path(directory) / "report.json", report)
        return report
    finally:
        store.close()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke", action="store_true", required=True)
    parser.add_argument("archive")
    parser.add_argument("directory")
    parser.add_argument("--broker-json", type=Path)
    args = parser.parse_args()
    options = json.loads(args.broker_json.read_text()) if args.broker_json else None
    run(args.archive, args.directory, broker_options=options)
