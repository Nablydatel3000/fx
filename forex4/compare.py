"""Predeclared bounded economic comparison. No external-test parameter selection."""

import sys, json, time, resource, hashlib, signal
from pathlib import Path
from dataclasses import replace, asdict
from itertools import product
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "forex_longterm"))
from market import load, Config, stamp
from fxpro_audit import EXPECTED
from broker import Broker
from features import generate
from first_passage import label
from learning import Models, Ensemble
from validation import folds, logloss
from diagnostics import probabilities
from economics import Window, differential, rank
from partitions import economic_partition
from optimize import optimize
from storage import Store, identity, atomic_json
from statistics_fx import holm
from scipy.stats import binomtest

BASE = Broker(daily_target=50)
SCENARIOS = {
    "minimal": replace(BASE, commission=0, slip=0, swap_buy=0, swap_sell=0),
    "base": BASE,
    **{
        f"stress{s}": replace(
            BASE, fixed_spread=s, commission=12, slip=5, swap_buy=10, swap_sell=10
        )
        for s in (14, 18, 20, 25)
    },
}
TASKS = list(product((1, -1), (30, 75, 150), (30, 120)))
STOP = False


def check():
    if STOP:
        raise InterruptedError("saved trials retained")


def stop(*_):
    global STOP
    STOP = True


def strategy(config, points, horizon):
    return Config(
        tf=1,
        once=False,
        width=24,
        carry=True,
        sl=points * config["sl_multiple"],
        rr=2,
        trail=100,
        model="A",
        hold=horizon,
    )


def selected(indices, p, side, threshold):
    return tuple(
        (int(i), side)
        for i, probability in zip(indices, p, strict=True)
        if probability >= threshold
    )


def fit(X, y, train, cal, config, side):
    model = Models(depth=config["depth"], iterations=8, side=side).fit(
        X[train], y[train]
    )
    probabilities_cal = model.probabilities(X[cal])
    ensemble = Ensemble().fit(
        probabilities_cal, y[cal], model.regimes.transform(X[cal])
    )
    return model, ensemble


def predict(model, ensemble, X):
    return ensemble.predict(model.probabilities(X), model.regimes.transform(X))


def run(path, directory, max_folds=3):
    if max_folds != 3:
        raise ValueError("bounded comparison fixed at three folds")
    check()
    started = time.monotonic()
    b, passport = load(path, "Europe/Helsinki", "FxPro", check)
    if passport["sha256"] != EXPECTED or len(b) != 999505:
        raise ValueError("archive")
    code = hashlib.sha256(
        b"".join(p.read_bytes() for p in sorted(Path(__file__).parent.glob("*.py")))
    ).hexdigest()
    manifest = dict(
        code=code,
        archive=passport["sha256"],
        mode="bounded-economic-comparison",
        tasks=TASKS,
        folds=3,
        scenarios={k: asdict(v) for k, v in SCENARIOS.items()},
        entry_stride=15,
        seed=41,
        proposals=6,
        thresholds=[0.15, 0.30, 0.60],
        space=dict(depth=[1, 2], threshold=[0.15, 0.30, 0.60], sl_multiple=[1, 2]),
        warning="all broker conditions unconfirmed; only development history",
    )
    store = Store(directory, manifest)
    directory = Path(directory)
    try:
        cache = store.get("features")
        feature_file = directory / "features.npz"

        def checksum(file):
            return hashlib.sha256(Path(file).read_bytes()).hexdigest()

        if cache:
            if checksum(feature_file) != cache["sha256"]:
                raise ValueError("feature cache")
            with np.load(feature_file, allow_pickle=False) as data:
                X, indices, t = (data[k] for k in ("X", "indices", "t"))
        else:
            rows = list(generate(b, range(720, 90720, 15)))
            indices = np.array([i for i, x in rows])
            X = np.array([x for i, x in rows])
            t = np.array([b[i][0] for i in indices])
            np.savez(feature_file, X=X, indices=indices, t=t)
            store.artifact("features", dict(sha256=checksum(feature_file)))
        utc = np.fromiter((row[0] for row in b), dtype=np.int64, count=len(b))
        result = dict(
            manifest=manifest,
            comparison=[],
            candidate_status="none approved",
            coverage="early 2024 development; no independent holdout",
            conditional_tests=[],
        )
        for side, points, horizon in TASKS:
            check()
            task = f"{side}_{points}_{horizon}"
            outcomes = [
                label(
                    b,
                    int(i),
                    side,
                    points,
                    horizon,
                    BASE.commission,
                    BASE.slip,
                    BASE.swap_buy,
                    BASE.swap_sell,
                )
                for i in indices
            ]
            y = np.array([int(x.result == "win") for x in outcomes])
            available = np.array([x.available_at for x in outcomes])
            valid = np.array(
                [x.result not in ("missing", "censored") for x in outcomes]
            )
            windows = []
            fold_reports = []
            all_prediction = []
            all_labels = []
            known_prediction = []
            for k, fold in enumerate(
                folds(t, available, 21 * 1440, 7 * 1440, 7 * 1440)
            ):
                if k >= max_folds:
                    break
                check()
                key = f"fold:{task}:{k}"
                cached = store.get(key)
                a = int(np.searchsorted(utc, fold.cutoff))
                z = int(np.searchsorted(utc, fold.cutoff + 7 * 1440))
                if cached:
                    pfile = directory / cached["predictions_file"]
                    if checksum(pfile) != cached["predictions_hash"]:
                        raise ValueError("predictions cache")
                    with np.load(pfile, allow_pickle=False) as saved:
                        prediction = saved["probability"]
                        test = saved["test"]
                    config = cached["config"]
                    report = cached
                else:
                    train = fold.train[valid[fold.train]]
                    cal = fold.calibration[valid[fold.calibration]]
                    test = fold.test
                    if min(len(train), len(cal), len(test)) < 100:
                        raise ValueError("insufficient bounded comparison sample")
                    inner, inner_cal, assess, assess_start, train_end = (
                        economic_partition(t, available, valid, train, fold.cutoff)
                    )
                    evaluation_start = int(np.searchsorted(utc, assess_start))
                    evaluation_end = int(np.searchsorted(utc, fold.cutoff - 7 * 1440))
                    models = {}

                    def objective(config):
                        check()
                        depth = config["depth"]
                        if depth not in models:
                            model, ensemble = fit(X, y, inner, inner_cal, config, side)
                            models[depth] = predict(model, ensemble, X[assess])
                        pp = models[depth]
                        events = selected(
                            indices[assess], pp, side, config["threshold"]
                        )
                        w = Window(
                            evaluation_start,
                            evaluation_end,
                            events,
                            strategy(config, points, horizon),
                            evaluation_start,
                        )
                        _, _, metrics = differential(b, [w], BASE)
                        mask = valid[assess] & (
                            available[assess] < fold.cutoff - 7 * 1440
                        )
                        score = rank(metrics)
                        body = dict(
                            economic_rank=list(score),
                            metrics=metrics,
                            logloss=logloss(y[assess[mask]], pp[mask]),
                            assess_start_utc=int(assess_start),
                            assess_end_utc=fold.cutoff - 7 * 1440,
                        )
                        return float(metrics["net_cents"]), body

                    class Trials:
                        def trial(self, c):
                            return store.trial(dict(task=task, fold=k, **c))

                        def save(self, c, s, body):
                            store.save(dict(task=task, fold=k, **c), s, body)

                    config, optimization = optimize(
                        Trials(),
                        objective,
                        manifest["space"],
                        budget=6,
                        seed=41,
                        rank_field="economic_rank",
                    )
                    # Economic parameters are already frozen. Calibration adjusts only ensemble
                    # weights using data preceding the test, never OOS P&L.
                    model, ensemble = fit(X, y, train, cal, config, side)
                    component_predictions = model.probabilities(X[test])
                    prediction = ensemble.predict(
                        component_predictions, model.regimes.transform(X[test])
                    )
                    known = valid[test] & (available[test] < fold.cutoff + 7 * 1440)
                    report = dict(
                        task=task,
                        fold=k,
                        config=config,
                        optimization=optimization,
                        train=len(train),
                        calibration=len(cal),
                        test=len(test),
                        known_test_labels=int(known.sum()),
                        train_positive_rate=float(y[train].mean()),
                        test_diagnostic=probabilities(
                            prediction[known], y[test[known]]
                        ),
                        all_prediction_distribution=probabilities(prediction),
                        weights=ensemble.weights.tolist(),
                        component_distribution={
                            name: probabilities(component_predictions[:, j])
                            for j, name in enumerate(
                                ("logistic", "boosting", "markov", "smc")
                            )
                        },
                        threshold=config["threshold"],
                        frozen_at_utc=fold.cutoff,
                        training_prior=float(y[train].mean()),
                        predictions_file=f"{task}-fold{k}.npz",
                    )
                    pfile = directory / report["predictions_file"]
                    np.savez(
                        pfile,
                        probability=prediction,
                        test=test,
                        indices=indices[test],
                        labels=y[test],
                        available=available[test],
                        valid=valid[test],
                    )
                    report["predictions_hash"] = checksum(pfile)
                    store.artifact(key, report)
                w = Window(
                    a,
                    z,
                    selected(indices[test], prediction, side, config["threshold"]),
                    strategy(config, points, horizon),
                    a,
                )
                windows.append(w)
                fold_reports.append(report)
                known = valid[test] & (available[test] < fold.cutoff + 7 * 1440)
                all_prediction.extend(prediction.tolist())
                known_prediction.extend(prediction[known].tolist())
                all_labels.extend(y[test[known]].tolist())
            if len(windows) != 3:
                raise ValueError("three OOS windows required")
            account_reports = {}
            for scenario, r in SCENARIOS.items():
                for lev in (100, 200, 500):
                    check()
                    r = replace(r, leverage=lev)
                    trades, book, metrics = differential(b, windows, r)
                    filename = f"{task}-{scenario}-{lev}-trades.json"
                    atomic_json(directory / filename, [x._asdict() for x in trades])
                    account_reports[f"{scenario}/{lev}"] = dict(
                        **metrics, ledger_file=filename
                    )
            diagnostic = probabilities(known_prediction, all_labels)
            # Paired benchmark is illustrative only; Holm corrects this fixed family.
            baseline = np.array(
                [
                    fold_reports[i]["training_prior"]
                    for i in range(3)
                    for _ in range(fold_reports[i]["known_test_labels"])
                ]
            )
            yp = np.array(all_labels)
            pred = np.clip(known_prediction, 1e-8, 1 - 1e-8)
            diff = (-yp * np.log(baseline) - (1 - yp) * np.log(1 - baseline)) - (
                -yp * np.log(pred) - (1 - yp) * np.log(1 - pred)
            )
            # Nonoverlapping fold blocks rather than treating overlapping labels as iid.
            position = 0
            blocks = []
            for fr in fold_reports:
                n = fr["known_test_labels"]
                blocks.append(float(np.mean(diff[position : position + n])))
                position += n
            pv = float(
                binomtest(
                    sum(x > 0 for x in blocks), len(blocks), 0.5, alternative="greater"
                ).pvalue
            )
            row = dict(
                task=task,
                side=side,
                points=points,
                horizon=horizon,
                folds=fold_reports,
                diagnostic=diagnostic,
                forecast_distribution=probabilities(all_prediction),
                accounts=account_reports,
                block_sign_pvalue=pv,
            )
            result["comparison"].append(row)
            print(
                json.dumps(
                    dict(
                        task=task,
                        thresholds=[x["threshold"] for x in fold_reports],
                        base500=account_reports["base/500"],
                    )
                ),
                flush=True,
            )
        result["holm_accepted_tasks"] = holm(
            [r["block_sign_pvalue"] for r in result["comparison"]]
        )
        result["runtime"] = dict(
            seconds=time.monotonic() - started,
            cpu_seconds=time.process_time(),
            peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        )
        atomic_json(directory / "report.json", result)
        return result
    finally:
        store.close()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    if len(sys.argv) != 4 or sys.argv[1] != "--limited":
        raise SystemExit("compare.py --limited archive.zip private-new-directory")
    run(sys.argv[2], sys.argv[3])
