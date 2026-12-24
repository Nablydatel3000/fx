"""Frozen probability distribution and out-of-sample calibration diagnostics."""

import csv, json, hashlib
from pathlib import Path
import numpy as np
from validation import logloss


def probabilities(p, y=None):
    p = np.asarray(p, dtype=float)
    if np.any(~np.isfinite(p)) or np.any((p < 0) | (p > 1)):
        raise ValueError("probabilities")
    if not len(p):
        return dict(n=0)
    edges = np.linspace(0, 1, 11)
    result = dict(
        n=len(p),
        min=float(p.min()),
        max=float(p.max()),
        mean=float(p.mean()),
        std=float(p.std()),
        quantiles=dict(
            zip(
                ("q01", "q10", "q50", "q90", "q99"),
                np.quantile(p, [0.01, 0.1, 0.5, 0.9, 0.99]).tolist(),
            )
        ),
        histogram=np.histogram(p, edges)[0].tolist(),
        bin_edges=edges.tolist(),
        at_least_060=int((p >= 0.6).sum()),
    )
    if y is None:
        return result
    y = np.asarray(y, dtype=int)
    if len(y) != len(p) or np.any((y != 0) & (y != 1)):
        raise ValueError("labels")
    bins = np.minimum((p * 10).astype(int), 9)
    calibration = []
    ece = 0
    for i in range(10):
        mask = bins == i
        if not mask.any():
            continue
        prediction = float(p[mask].mean())
        observed = float(y[mask].mean())
        ece += float(mask.mean()) * abs(prediction - observed)
        calibration.append(
            dict(bin=i, n=int(mask.sum()), predicted=prediction, observed=observed)
        )
    result.update(
        base_rate=float(y.mean()),
        brier=float(np.mean((p - y) ** 2)),
        logloss=logloss(y, p),
        ece=ece,
        reliability=calibration,
    )
    return result


def historical(folder):
    folder = Path(folder)
    report = json.loads((folder / "first-run.json").read_text())
    if (
        report["manifest"]["code"]
        != "e250a15f23f9c42a8bb414fbaf77dd4c7f0495126bc9ba913a4c6bd807e51d3d"
    ):
        raise ValueError("af0c256 source identity mismatch")
    all_p = []
    all_y = []
    folds = []
    for fold in report["folds"]:
        file = folder / fold["predictions"]
        if hashlib.sha256(file.read_bytes()).hexdigest() != fold["predictions_sha256"]:
            raise ValueError("prediction integrity")
        with file.open() as stream:
            rows = list(csv.DictReader(stream))
        p = [float(x["probability"]) for x in rows]
        y = [int(x["outcome"]) for x in rows]
        all_p.extend(p)
        all_y.extend(y)
        folds.append(
            dict(fold=fold["fold"], weights=fold["weights"], **probabilities(p, y))
        )
    return dict(
        source_commit="af0c256",
        source_manifest=report["manifest"],
        aggregate=probabilities(all_p, all_y),
        folds=folds,
        reason="All recorded probabilities are below the frozen 0.60 gate; account filters never ran for these forecasts.",
        limitations=[
            "Raw predictions of individual model components were not stored in af0c256, so their distribution cannot be reconstructed without retraining.",
            "Calibration bins are descriptive on previously used data, not independent evidence.",
        ],
    )


if __name__ == "__main__":
    import sys

    Path(sys.argv[2]).write_text(json.dumps(historical(sys.argv[1]), indent=2))
