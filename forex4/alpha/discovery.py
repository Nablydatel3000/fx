"""Finite preregistered state/outcome study. Never constructs or executes orders."""

import os, sys, json, time, signal, hashlib, gzip, resource, gc, csv
from pathlib import Path
import numpy as np
from scipy.ndimage import maximum_filter1d, minimum_filter1d
from .data import (
    arrays,
    frames,
    quotes,
    contiguous_end,
    TIMEFRAMES,
    HORIZONS,
    LEVELS,
    FAMILIES,
)
from .kernel import build, hits
from .statistics import inference, holm_adjust, block_bootstrap
from storage import Store, identity, atomic_json

STOP = False


def stop(*_):
    global STOP
    STOP = True


def check():
    if STOP:
        raise InterruptedError("completed chunks retained")


def level_metrics(hit, group, indices, entry, op, horizon, complete, atr):
    out = []
    for k, name in enumerate(LEVELS):
        g = group if k < 11 else group[np.isfinite(atr[group]) & (atr[group] > 0)]
        if not len(g):
            out.append(dict(level=name, n=0))
            continue
        up = np.asarray(hit[g, k, 0])
        down = np.asarray(hit[g, k, 1])
        yes_up = up < horizon
        yes_down = down < horizon
        tie = yes_up & yes_down & (up == down)
        win = yes_up & (~yes_down | (up < down))
        loss = yes_down & (~yes_up | (down < up))
        ambiguous = np.zeros(len(g), dtype=bool)
        if tie.any():
            at = np.flatnonzero(tie)
            barrier = (
                float(name)
                if k < 11
                else np.ceil(atr[g[at]] * (0.5 if k == 11 else 1 if k == 12 else 2))
            )
            opening = op[indices[g[at]] + up[at]] - entry[g[at]]
            win[at] = opening >= barrier
            loss[at] = opening <= -barrier
            ambiguous[at] = ~win[at] & ~loss[at]
        known = yes_up | yes_down | complete[g]
        decided = win | loss | ambiguous
        times = np.minimum(up[decided], down[decided])
        out.append(
            dict(
                level=name,
                n=len(g),
                known=int(known.sum()),
                unknown=int((~known).sum()),
                up_reached=int(yes_up.sum()),
                down_reached=int(yes_down.sum()),
                win_first=int(win.sum()),
                loss_first=int(loss.sum()),
                ambiguous=int(ambiguous.sum()),
                timeout=int((known & ~decided).sum()),
                win_probability_known=(
                    float(win.sum() / known.sum()) if known.any() else None
                ),
                mean_first_hit_minute=float(times.mean()) if len(times) else None,
            )
        )
    return out


def periods(values, codes, labels):
    counts = np.bincount(codes, minlength=len(labels))
    sums = np.bincount(codes, weights=values, minlength=len(labels))
    return {
        name: dict(
            n=int(count), mean_net_points=float(total / count) if count else None
        )
        for name, count, total in zip(labels, counts, sums)
    }


def confirm_bootstrap(row, a):
    frame = frames(a, row["tf"])
    indices = frame["indices"]
    h = row["horizon"]
    j = np.searchsorted(a["utc"], a["utc"][indices] + h)
    safe = np.minimum(j, len(a["utc"]) - 1)
    valid = (
        (j < len(a["utc"]))
        & (a["utc"][safe] == a["utc"][indices] + h)
        & (frame["categories"][row["family"]] == row["state"])
    )
    _, _, op, entry = quotes(a, indices, row["side"], compact=True)
    values = (op[safe] - entry)[valid]
    days = np.unique(a["server"] // 1440)
    codes = np.searchsorted(days, a["server"][indices[valid]] // 1440)
    return block_bootstrap(
        values, codes, len(days), block=max(5, (h + 1439) // 1440 + 2)
    )


def run(path, directory, benchmark=False):
    started = time.monotonic()
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    binary = build(directory)
    a, passport = arrays(path)
    source = Path(__file__).parent
    code = hashlib.sha256(
        b"".join(
            p.read_bytes()
            for p in sorted(source.glob("*"))
            if p.suffix in (".py", ".cpp")
        )
    ).hexdigest()
    tfs = (1,) if benchmark else TIMEFRAMES
    horizons = (1, 60) if benchmark else HORIZONS
    manifest = dict(
        mode="alpha-discovery-benchmark" if benchmark else "alpha-discovery",
        archive=passport["sha256"],
        code=code,
        timeframes=tfs,
        horizons=horizons,
        levels=LEVELS,
        states=FAMILIES,
        cost_scenario=dict(
            commission=8, slip=2, swap_buy=5, swap_sell=5, confirmed=False
        ),
        minimum_inference_observations=200,
        minimum_inference_days=60,
        hac_days=5,
        levels_order="observed contiguous prefix, same-bar ties resolved only at open",
        selection="Holm over economic, conditional, gross and random-control tests; bootstrap confirmation",
    )
    store = Store(directory, manifest)
    atomic_json(directory / "manifest.json", manifest)
    day_values = np.unique(a["server"] // 1440)
    total_days = len(day_values)
    from datetime import datetime, timezone

    day_month = np.array(
        [
            datetime.fromtimestamp(int(d) * 86400, timezone.utc).strftime("%Y-%m")
            for d in day_values
        ]
    )
    labels = np.unique(day_month).tolist()
    day_month_code = np.searchsorted(labels, day_month)
    quarters = sorted(
        set(x[:4] + "-Q" + str((int(x[5:]) - 1) // 3 + 1) for x in labels)
    )
    years = sorted(set(x[:4] for x in labels))
    day_q = np.array(
        [
            quarters.index(x[:4] + "-Q" + str((int(x[5:]) - 1) // 3 + 1))
            for x in day_month
        ]
    )
    day_y = np.array([years.index(x[:4]) for x in day_month])
    prefix_end = np.minimum(contiguous_end(a["utc"]), len(a["utc"]) - 1)
    chunk_ids = []
    timings = []
    try:
        for tf in tfs:
            check()
            begin = time.monotonic()
            frame = frames(a, tf)
            indices = frame["indices"]
            n = len(indices)
            d = np.searchsorted(day_values, a["server"][indices] // 1440)
            groups = [
                (family, state)
                for family, count in FAMILIES.items()
                for state in range(count)
                if np.any(frame["categories"][family] == state)
            ]
            print(
                json.dumps(
                    dict(
                        stage="features",
                        tf=tf,
                        events=n,
                        rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                    )
                ),
                flush=True,
            )
            for side in (1, -1):
                check()
                hitfile = directory / f"hits-{tf}-{side}.bin"
                if hitfile.exists() and hitfile.stat().st_size == n * 14 * 4:
                    hit = np.memmap(hitfile, mode="r", dtype="<u2", shape=(n, 14, 2))
                else:
                    hit = hits(binary, a, frame, side, hitfile)
                qhigh, qlow, op, entry = quotes(a, indices, side, compact=True)
                for horizon in horizons:
                    check()
                    key = f"chunk:{tf}:{side}:{horizon}"
                    chunk_ids.append(key)
                    if store.get(key) is not None:
                        continue
                    target = a["utc"][indices] + horizon
                    j = np.searchsorted(a["utc"], target).astype("i4")
                    safe = np.minimum(j, len(a["utc"]) - 1)
                    endpoint = (j < len(a["utc"])) & (a["utc"][safe] == target)
                    complete = prefix_end[indices] - indices >= horizon
                    net = (op[safe] - entry).astype("i4")
                    gross = side * (a["open"][safe] - a["open"][indices])
                    random = np.random.default_rng(41 + tf * 31 + horizon).choice(
                        np.array([-1, 1], dtype="i1"), size=n
                    )
                    current_spread = (
                        a["spread"][indices] if side == 1 else a["spread"][safe]
                    )
                    opposite_spread = (
                        a["spread"][safe] if side == 1 else a["spread"][indices]
                    )
                    swap = gross - net - current_spread - 12
                    opposite = -gross - opposite_spread - 12 - swap
                    random_net = np.where(random == side, net, opposite)
                    day_n = np.bincount(d[endpoint], minlength=total_days)
                    day_sum = np.bincount(
                        d[endpoint], weights=net[endpoint], minlength=total_days
                    )
                    day_mean = day_sum / np.maximum(day_n, 1)
                    upper = (
                        maximum_filter1d(
                            qhigh,
                            size=horizon,
                            origin=-(horizon // 2),
                            mode="constant",
                            cval=np.iinfo(qhigh.dtype).min,
                        )[indices]
                        - entry
                    )
                    lower = (
                        minimum_filter1d(
                            qlow,
                            size=horizon,
                            origin=-(horizon // 2),
                            mode="constant",
                            cval=np.iinfo(qlow.dtype).max,
                        )[indices]
                        - entry
                    )
                    rows = []
                    for family, state in groups:
                        g = np.flatnonzero(frame["categories"][family] == state).astype(
                            "u4"
                        )
                        valid = g[endpoint[g]]
                        known = g[complete[g]]
                        values = net[valid]
                        raw = gross[valid]
                        days = d[valid]
                        if not len(values):
                            continue
                        econ = inference(values, days, total_days)
                        contrast = inference(values - day_mean[days], days, total_days)
                        stat = inference(raw, days, total_days)
                        control = inference(
                            values - random_net[valid], days, total_days
                        )
                        quantiles = np.quantile(
                            values, [0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99]
                        ).tolist()
                        month = periods(values, day_month_code[days], labels)
                        row = dict(
                            id=f"{tf}/{side}/{horizon}/{family}/{state}",
                            tf=tf,
                            side=side,
                            horizon=horizon,
                            family=family,
                            state=state,
                            entries=len(g),
                            endpoint_known=len(valid),
                            endpoint_unknown=len(g) - len(valid),
                            path_complete=len(known),
                            growth_probability=float(np.mean(raw * side > 0)),
                            decline_probability=float(np.mean(raw * side < 0)),
                            positive_net_probability=float(np.mean(values > 0)),
                            median_net_points=float(np.median(values)),
                            median_gross_points=float(np.median(raw)),
                            gross_quantiles=np.quantile(raw, [0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99]).tolist(),
                            costs=dict(mean_historical_spread=float(current_spread[valid].mean()),
                                       mean_scenario_swap=float(swap[valid].mean())),
                            scenario_means={
                                "historical_minimal": float(raw.mean()-current_spread[valid].mean()),
                                "historical_base": float(values.mean()),
                                **{f"fixed_{sp}_base": float(raw.mean()-sp-12-swap[valid].mean()) for sp in (14,18,20,25)}
                            },
                            net_quantiles=quantiles,
                            mfe_net_mean=(
                                float(np.mean(upper[known])) if len(known) else None
                            ),
                            mae_net_mean=(
                                float(np.mean(lower[known])) if len(known) else None
                            ),
                            economic=econ,
                            conditional=contrast,
                            gross=stat,
                            random_control=control,
                            monthly=month,
                            quarterly=periods(values, day_q[days], quarters),
                            annual=periods(values, day_y[days], years),
                            levels=level_metrics(
                                hit,
                                g,
                                indices,
                                entry,
                                op,
                                horizon,
                                complete,
                                frame["atr"],
                            ),
                        )
                        rows.append(row)
                    store.artifact(key, rows)
                    print(
                        json.dumps(
                            dict(
                                stage="statistics",
                                tf=tf,
                                side=side,
                                horizon=horizon,
                                states=len(rows),
                                rss_kib=resource.getrusage(
                                    resource.RUSAGE_SELF
                                ).ru_maxrss,
                            )
                        ),
                        flush=True,
                    )
                hit._mmap.close()
                del hit, qhigh, qlow, op, entry
            timings.append(dict(tf=tf, seconds=time.monotonic() - begin, events=n))
            del frame, groups
            gc.collect()
        # Correction is done over the complete predefined family, not only winners.
        entries = []
        for key in chunk_ids:
            for row in store.get(key):
                entries.append(
                    (
                        row["id"],
                        [
                            row[name]["pvalue"]
                            for name in (
                                "economic",
                                "conditional",
                                "gross",
                                "random_control",
                            )
                        ],
                    )
                )
        adjusted = holm_adjust(
            [v for key, pvalues in entries for v in pvalues]
        ).reshape(-1, 4)
        correction = {
            key: values.tolist() for (key, pvalues), values in zip(entries, adjusted)
        }
        primary = []
        economic_survivors = []
        stat_survivors = []
        output = directory / "effects.jsonl.gz"
        temporary = directory / "effects.partial.gz"
        with gzip.open(temporary, "wt", encoding="utf-8") as stream:
            for key in chunk_ids:
                for row in store.get(key):
                    row["holm"] = dict(
                        zip(
                            ("economic", "conditional", "gross", "random_control"),
                            correction[row["id"]],
                        )
                    )
                    eligible = (
                        row["holm"]["economic"] < 0.05
                        and row["holm"]["conditional"] < 0.05
                        and row["economic"]["mean"] > 0
                    )
                    if row["holm"]["gross"] < 0.05 or row["holm"]["conditional"] < 0.05:
                        stat_survivors.append(row["id"])
                    if eligible:
                        row["bootstrap"] = confirm_bootstrap(row, a)
                        row["economic_gate"] = row["bootstrap"]["interval"][0] > 0
                        if row["economic_gate"]:
                            economic_survivors.append(row["id"])
                    primary.append(
                        dict(
                            id=row["id"],
                            mean_net_points=row["economic"]["mean"],
                            n=row["economic"]["n"],
                            p_economic_adjusted=row["holm"]["economic"],
                            p_conditional_adjusted=row["holm"]["conditional"],
                        )
                    )
                    stream.write(json.dumps(row, allow_nan=False) + "\n")
        temporary.replace(output)
        with (directory / "summary.csv").open("w", newline="") as stream:
            writer=csv.DictWriter(stream, fieldnames=list(primary[0]))
            writer.writeheader()
            writer.writerows(primary)
        # No trade-rule optimization is permitted by this stage. Effects that survive
        # are research hypotheses requiring chronological replication and bootstrap.
        report = dict(
            manifest=manifest,
            passport=passport,
            rows=len(entries),
            tests=len(entries) * 4,
            statistical_survivors=stat_survivors,
            economic_survivors=economic_survivors,
            ranked_descriptive_means=sorted(
                primary, key=lambda x: x["mean_net_points"], reverse=True
            )[:30],
            timings=timings,
            runtime=dict(
                seconds=time.monotonic() - started,
                cpu_seconds=time.process_time(),
                peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                children_rss_kib=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
            ),
            status="discovery only; no trading candidates approved",
            limitations=[
                "research history reused; no independent confirmation",
                "original literature access blocked by network policy",
                "macro and cross-market data unavailable",
                "M1 Ask reconstructed from representative SPREAD",
                "HAC t approximation, overlapping outcomes and unknown past trial count remain limitations",
            ],
        )
        atomic_json(directory / "report.json", report)
        return report
    finally:
        store.close()


if __name__ == "__main__":
    import argparse

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    parser = argparse.ArgumentParser()
    parser.add_argument("archive")
    parser.add_argument("directory")
    parser.add_argument("--benchmark", action="store_true")
    args = parser.parse_args()
    run(args.archive, args.directory, args.benchmark)
