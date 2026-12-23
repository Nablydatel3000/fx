"""One sealed evaluation per registered archive, independent of the worker."""

import json
from pathlib import Path
from market import Config, Cost, digest, load, stamp
from analysis_fx import evaluate
from research import ident, compare


def reserve(folder, archive, roster):
    folder = Path(folder)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = digest(archive)
    out = folder / data
    # Reserve before reading observations. Interrupted runs also consume the seal.
    out.mkdir(mode=0o700)
    (out / "frozen.json").write_text(json.dumps(roster, sort_keys=True))
    return out


def validate(folder, archive, zone, source, export):
    roster = json.loads(Path(export).read_text())
    if not roster or any(
        row["stage"] != 7 or ident(Config(**row["config"])) != row["id"]
        for row in roster
    ):
        raise ValueError("invalid roster")
    out = reserve(folder, archive, roster)
    b, meta = load(archive, zone, source)
    if meta["sha256"] != out.name or meta["first"] < "2027-01-01":
        raise ValueError("holdout must be new")
    labels = sorted({stamp(row[1]).strftime("%Y-%m") for row in b})
    if len(labels) < 3:
        raise ValueError("need intervening complete months")
    with (out / "evaluation.jsonl").open("x") as f:
        f.write(json.dumps(meta) + "\n")
        for row in roster:
            p = Config(**row["config"])
            compare(b, p, 0, len(b))
            metrics = evaluate(b, p, Cost(), [(0, len(b))], labels[1:-1])
            f.write(json.dumps(dict(id=row["id"], metrics=metrics)) + "\n")


if __name__ == "__main__":
    import sys

    validate(*sys.argv[1:])
