"""Compiled first-hit queries with checksummed inputs and bounded working files."""

import hashlib, json, subprocess, tempfile
from pathlib import Path
import numpy as np
from .data import contiguous_end, quotes


def build(directory):
    source = Path(__file__).with_name("first_hits.cpp")
    binary = Path(directory) / "first_hits"
    checksum = hashlib.sha256(source.read_bytes()).hexdigest()
    stamp = binary.with_suffix(".json")
    if (
        not binary.exists()
        or not stamp.exists()
        or json.loads(stamp.read_text())["source"] != checksum
    ):
        subprocess.run(
            [
                "g++",
                "-std=c++17",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(source),
                "-o",
                str(binary),
            ],
            check=True,
        )
        stamp.write_text(json.dumps(dict(source=checksum)))
    return binary


def hits(binary, a, frame, side, output, maximum=2880, price_only=False):
    indices = frame["indices"]
    n = len(a["utc"])
    m = len(indices)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        prefix = Path(tmp)
        if price_only:
            h, l = (a["high"], a["low"]) if side == 1 else (-a["low"], -a["high"])
            entry = side * a["open"][indices]
        else:
            h, l, op, entry = quotes(a, indices, side, compact=True)
        for name, value in [
            ("high", h),
            ("low", l),
            ("entry", entry),
            ("indices", indices.astype("<u4")),
            (
                "ends",
                np.minimum(
                    contiguous_end(a["utc"]),
                    n if a.get("last_bar_closed", True) else n - 1,
                )[indices],
            ),
            ("atr", frame["atr"].astype("<f8")),
        ]:
            np.asarray(
                value, dtype="<i8" if name in ("high", "low", "entry") else value.dtype
            ).tofile(prefix / (name + ".bin"))
        del h, l
        subprocess.run(
            [str(binary), str(prefix) + "/", str(n), str(m), str(output)], check=True
        )
    expected = m * 14 * 2 * 2
    if output.stat().st_size != expected:
        raise ValueError("kernel output length")
    return np.memmap(output, mode="r", dtype="<u2", shape=(m, 14, 2))
