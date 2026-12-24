"""Availability-time alignment for licensed external quotes and first releases."""

from dataclasses import dataclass
from bisect import bisect_right


@dataclass(frozen=True)
class Record:
    event_at: int
    available_at: int
    value: float
    vintage: str
    source: str


def align(decisions, records, max_age):
    records = sorted(records, key=lambda r: r.available_at)
    if max_age < 0 or any(r.available_at < r.event_at for r in records):
        raise ValueError("availability")
    times = [r.available_at for r in records]
    out = []
    for t in decisions:
        i = bisect_right(times, t) - 1
        row = records[i] if i >= 0 else None
        out.append(row if row and 0 <= t - row.available_at <= max_age else None)
    return out


def first_release(records):
    out = {}
    for r in sorted(records, key=lambda x: x.available_at):
        out.setdefault((r.source, r.event_at), r)
    return list(out.values())
