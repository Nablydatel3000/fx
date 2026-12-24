"""Conditional first-passage rates, conservative ambiguity and uncertainty."""

import math
from collections import Counter


def wilson(wins, n, z=1.96):
    if n == 0:
        return (0.0, 1.0)
    p = wins / n
    d = 1 + z * z / n
    center = (p + z * z / (2 * n)) / d
    span = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0, center - span), min(1, center + span)


def conditional(outcomes, groups, cutoff):
    counts = {}
    for row, group in zip(outcomes, groups, strict=True):
        if row.available_at >= cutoff:
            continue
        counts.setdefault(str(group), Counter())[row.result] += 1
    result = {}
    for group, c in counts.items():
        # Timeout contributes to opportunity count but not a synthetic loss.
        n = sum(c[k] for k in ("win", "loss", "ambiguous", "timeout"))
        decided = c["win"] + c["loss"] + c["ambiguous"]
        result[group] = dict(
            counts=dict(c),
            opportunities=n,
            decided=decided,
            win_per_opportunity=c["win"] / n if n else None,
            decisive_win_rate=c["win"] / decided if decided else None,
            interval=wilson(c["win"], n),
        )
    return result


def holm(pvalues, alpha=0.05):
    order = sorted(range(len(pvalues)), key=pvalues.__getitem__)
    accepted = []
    for rank, i in enumerate(order):
        if not 0 <= pvalues[i] <= 1:
            raise ValueError("pvalue")
        if pvalues[i] > alpha / (len(order) - rank):
            break
        accepted.append(i)
    return accepted
