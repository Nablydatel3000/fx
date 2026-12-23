import csv, hashlib, io, zipfile, calendar
from pathlib import Path
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from decimal import Decimal
from array import array
from contextlib import ExitStack
from dataclasses import dataclass
from collections import deque, Counter


def stamp(t):
    return datetime.fromtimestamp(t * 60, timezone.utc)


def minute(s):
    return calendar.timegm(datetime.fromisoformat(s).timetuple()) // 60


def digest(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class Series:
    def __init__(self):
        self.a = array("i")

    def __len__(self):
        return len(self.a) // 7

    def __getitem__(self, i):
        if i < 0:
            i += len(self)
        if not 0 <= i < len(self):
            raise IndexError
        return tuple(self.a[i * 7 : i * 7 + 7])


def load(path, zone, source, progress=None):
    tz = ZoneInfo(zone)
    bars = Series()
    counts = Counter()
    checksum = digest(path)
    with ExitStack() as stack:
        f = stack.enter_context(open(path, "rb"))
        if zipfile.is_zipfile(f):
            f.seek(0)
            z = stack.enter_context(zipfile.ZipFile(f))
            files = [
                n for n in z.namelist() if n.lower().endswith((".csv", ".tsv", ".txt"))
            ]
            if len(files) != 1:
                raise ValueError("one export required")
            f = io.BufferedReader(stack.enter_context(z.open(files[0])))
        else:
            f.seek(0)
        enc = "utf-16" if f.peek(2)[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
        stream = io.TextIOWrapper(f, encoding=enc)
        header = stream.readline().strip().upper().replace("<", "").replace(">", "")
        sep = max("\t,;", key=header.count)
        if (
            header.split(sep)
            != "DATE TIME OPEN HIGH LOW CLOSE TICKVOL VOL SPREAD".split()
        ):
            raise ValueError("MT5 header required")
        prev = None
        for line, row in enumerate(csv.reader(stream, delimiter=sep), 2):
            if progress and line % 16384 == 0:
                progress()
            if len(row) != 9 or not all(row):
                raise ValueError(("incomplete", line))
            dt = datetime.fromisoformat(row[0].replace(".", "-") + "T" + row[1])
            if dt.second or dt.microsecond or dt.tzinfo:
                raise ValueError(line)
            local = dt.replace(tzinfo=tz)
            if local.utcoffset() != local.replace(fold=1).utcoffset():
                raise ValueError(("ambiguous/nonexistent DST", line))
            t = int(local.timestamp()) // 60
            m = calendar.timegm(dt.timetuple()) // 60
            if prev is not None:
                delta = t - prev
                if delta <= 0:
                    raise ValueError(("duplicate/order", line))
                if delta > 1:
                    counts["missing"] += delta - 1
                    counts["breaks" if delta >= 60 else "gaps"] += 1
                counts["offset_changes"] += int(m - last != delta)
            prev, last = t, m
            prices = [Decimal(x) * 100000 for x in row[2:6]]
            if any(
                not x.is_finite() or x != int(x) or not 10000 <= x <= 300000
                for x in prices
            ):
                raise ValueError(("units", line))
            o, h, l, c = map(int, prices)
            ticks, v, s = map(int, row[6:])
            if (
                not l <= min(o, c) <= max(o, c) <= h
                or ticks <= 0
                or min(v, s) < 0
                or s > 10000
            ):
                raise ValueError(("invalid bar", line))
            if s == 0 or s > 100:
                counts["spread_flags"] += 1
            bars.a.extend((t, m, o, h, l, c, s))
    if not bars or digest(path) != checksum:
        raise ValueError("empty or changed")
    return bars, dict(
        sha256=checksum,
        rows=len(bars),
        source=source,
        zone=zone,
        first=str(stamp(bars[0][1]))[:16],
        last=str(stamp(bars[-1][1]))[:16],
        point="0.00001",
        audit=dict(counts),
    )


@dataclass(frozen=True)
class Config:
    family: str = "pullback"
    tf: int = 30
    n: int = 20
    k: int = 100
    start: int = 14
    width: int = 4
    days: int = 127
    sl: int = 200
    rr: int = 2
    trail: int = 100
    model: str = "B"
    hold: int = 120
    threshold: int = 1
    carry: bool = False
    once: bool = True

    def __post_init__(self):
        if (
            self.n < 2
            or self.rr not in (2, 3)
            or min(self.sl, self.tf, self.n, self.width) <= 0
            or self.model not in list("ABCDEFG")
        ):
            raise ValueError(self)


@dataclass(frozen=True)
class Cost:
    fee: int = 8
    slip: int = 2
    swap: int = 5
    limit: int = 10
    spread: int | None = None
    skip: int = 0


def sign(x):
    return (x > 0) - (x < 0)


# Each rule returns signed direction or zero.
def momentum(x):
    return sign(x.d) if abs(x.d) > x.k else 0


def reversal(x):
    return -momentum(x) if x.d * x.body < 0 else 0


def pullback(x):
    return momentum(x) if x.d * (x.c - x.prev) < 0 else 0


def breakout(x):
    return int(x.c > x.hi + x.k) - int(x.c < x.lo - x.k)


def sweep(x):
    return int(x.l < x.lo - x.k < x.lo < x.c) - int(x.h > x.hi + x.k > x.hi > x.c)


def candle(x):
    return (
        sign(x.body)
        if abs(x.body) > x.k and x.body * x.pb < 0 and abs(x.body) > abs(x.pb)
        else 0
    )


def mean(x):
    return sign(x.avg - x.c) if abs(x.avg - x.c) > x.k else 0


def trend(x):
    return momentum(x) if x.d * (x.avg - x.c) > 0 else 0


def fvg(x):
    return int(x.l > x.oldh + x.k) - int(x.h < x.oldl - x.k)


def wick(x):
    return int(x.lower > x.k and x.lower > 2 * abs(x.body)) - int(
        x.upper > x.k and x.upper > 2 * abs(x.body)
    )


def impulse(x):
    return sign(x.body) if x.h - x.l > x.vol + x.k else 0


rules = {
    f.__name__: f
    for f in (
        momentum,
        reversal,
        pullback,
        breakout,
        sweep,
        candle,
        mean,
        trend,
        fvg,
        wick,
        impulse,
    )
}


class Features:
    def __init__(self, q, bar, k):
        o, self.h, self.l, self.c = bar
        self.k = k
        self.body = self.c - o
        self.prev = q[-1][3]
        self.pb = self.prev - q[-1][0]
        self.d = self.c - q[0][3]
        self.hi = max(b[1] for b in q)
        self.lo = min(b[2] for b in q)
        self.avg = sum(b[3] for b in q) / len(q)
        self.vol = sum(b[1] - b[2] for b in q) / len(q)
        self.oldh, self.oldl = q[-2][1:3]
        self.lower = min(o, self.c) - self.l
        self.upper = self.h - max(o, self.c)


def signals(b, p, a, z):
    q = deque(maxlen=p.n)
    count = 0
    last = None
    for i in range(a, z):
        t, m, o, h, l, c, _ = b[i]
        if last != (t - 1, m - 1):
            q.clear()
            count = 0
        last = t, m
        if m % p.tf == 0:
            first, hi, lo, count = o, h, l, 0
        elif not count:
            continue
        hi, lo, count = max(hi, h), min(lo, l), count + 1
        if count != p.tf:
            continue
        bar = (first, hi, lo, c)
        if len(q) == p.n and i + 1 < z and b[i + 1][:2] == (t + 1, m + 1):
            entry = m + 1
            if (entry // 60 - p.start) % 24 < p.width and p.days & (
                1 << ((entry // 1440 + 3) % 7)
            ):
                d = rules[p.family](Features(q, bar, p.k))
                if d:
                    yield i + 1, d
        q.append(bar)
