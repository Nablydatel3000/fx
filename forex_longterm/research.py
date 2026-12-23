from dataclasses import replace, asdict
import random, math, json, hashlib, itertools
from market import Config, Cost, rules, stamp, signals
from engines import fast, reference
from analysis_fx import evaluate

VERSION = "1.0.1"
SEED = 1234
BASE = Cost()
FIELDS = dict(
    family=list(rules),
    tf=[1, 5, 10, 15, 20, 30, 60],
    n=[5, 10, 20, 40],
    k=[10, 30, 50, 100, 150],
    sl=[100, 150, 200, 250, 300],
    rr=[2, 3],
    trail=[0, 50, 75, 100, 125, 150, 200],
    model=list("ABCDEFG"),
    hold=[30, 45, 60, 90, 120, 150, 180, 240],
    threshold=[1, 10, 20, 30, 50],
    carry=[True, False],
    once=[True, False],
)
WINDOWS = [(0, 24)] + list(itertools.product(range(24), (1, 2, 3, 4, 6, 8)))


def configs():
    rng = random.Random(SEED)
    yield Config()
    # Stratification by family, aggregation and session. Include every weekday mask.
    for name, tf in itertools.product(rules, FIELDS["tf"]):
        order = WINDOWS.copy()
        rng.shuffle(order)
        for i, (start, width) in enumerate(order):
            v = {k: rng.choice(vals) for k, vals in FIELDS.items()}
            v.update(family=name, tf=tf, start=start, width=width, days=i % 127 + 1)
            if v["model"] != "G":
                v["threshold"] = 1
            if v["model"] == "C":
                v["hold"] = 30
            yield Config(**v)


# Refinement changes one coordinate at a time. Sessions, exits and masks stay fixed.
def refinements(p, scale):
    for name, lower, upper, stride in (
        ("k", 10, 150, scale),
        ("sl", 100, 300, 2 * scale if scale > 1 else 1),
        ("n", 5, 40, max(1, scale // 5)),
    ):
        for direction in (-1, 1):
            v = getattr(p, name) + direction * stride
            if lower <= v <= upper:
                yield replace(p, **{name: v})


def train_rank(metrics):
    # Net profit never outranks consistency or drawdown.
    return (metrics["positive"], -metrics["equity"]["dd"], min(3, metrics["pf"]))


def discover(probe, seeds=None):
    """Probe returns only development metrics. One incumbent per family and TF."""
    current = {}

    def consider(p, generation, parent):
        metrics = probe(p, generation, parent)
        if failed(metrics):
            return False
        key = (p.family, p.tf)
        rank = train_rank(metrics)
        if key in current and rank <= current[key][0]:
            return False
        current[key] = (rank, p)
        return True

    for p in (configs() if seeds is None else seeds):
        consider(p, 0, None)
    generation = 0
    for scale in (10, 5, 2, 1):
        active = sorted(current)
        while active:
            generation += 1
            improved = []
            for key in active:
                parent = current[key][1]
                changed = False
                for p in refinements(parent, scale):
                    if consider(p, generation, ident(parent)):
                        changed = True
                if changed:
                    improved.append(key)
            active = improved


def ident(p):
    return hashlib.sha256(json.dumps(asdict(p), sort_keys=True).encode()).hexdigest()


def calendar_split(b):
    indices = {}
    for i, row in enumerate(b):
        m = stamp(row[1]).strftime("%Y-%m")
        indices.setdefault(m, i)
    months = [f"{y}-{m:02}" for y in range(2024, 2027) for m in range(1, 13)][4:]
    if any(m not in indices for m in months):
        raise ValueError("missing month")
    starts = [indices[m] for m in months] + [len(b)]

    def period(i, j):
        return ([(starts[i], starts[j])], months[i : min(j, 31)])

    return period


def compare(b, p, a, z, ledger=None):

    n = 0
    for left, right in itertools.zip_longest(
        reference(b, signals(b, p, a, z), p, BASE, a, z),
        fast(b, signals(b, p, a, z), p, BASE, a, z),
    ):
        if left != right:
            raise RuntimeError("engine mismatch")
        if ledger is not None:
            ledger.writerow(left)
        n += 1
    return n


def failed(m, minimum=30, pf=1.5):
    return [
        k
        for k, v in dict(
            sample=m["trades"] >= minimum,
            profit=m["net"] > 0,
            pf=m["pf"] != None and m["pf"] >= pf,
            months=m["positive"] >= 0.75,
            annual=all(
                x["net"] > 0 and (x["ratio"] or 0) >= 3
                for x in m.get("annual", {}).values()
                if x["complete"]
            ),
        ).items()
        if not v
    ]


def adjacent(p):
    for step in (-1, 1):
        yield replace(p, sl=p.sl + 10 * step)
        yield replace(p, k=p.k + 5 * step)
        yield replace(p, n=p.n + step)
        if p.width < 24:
            yield replace(p, start=(p.start + step) % 24)
        yield (
            replace(p, width=p.width + step)
            if 1 < p.width < 24
            else replace(p, width=p.width + (1 if p.width == 1 else -1))
        )


def screen(b, period, p, trials, cut=20, trained=None):
    result = dict(
        config=asdict(p), id=ident(p), stage=1, score=None, reason=[], tests=0
    )

    def run(i, j, q=p, cost=BASE, **options):
        result["tests"] += 1
        return evaluate(b, q, cost, *period(i, j), **options)

    if trained is not None:
        result["tests"] = 1
    train = result["train"] = run(0, 12) if trained is None else trained
    result["stage"] = 2
    result["reason"] = failed(train)
    if result["reason"]:
        return result
    # Freeze the candidate. A failed fold terminates evaluation.
    result["stage"] = 3
    folds = result["folds"] = []
    for i in range(12, 30, 2):
        fit = run(i - 6, i)
        if failed(fit, 15):
            result["reason"] = ["rolling train", i]
            return result
        test = run(i, i + 2)
        folds.append([i, fit["net"], test["net"]])
        if test["net"] <= 0 or test["trades"] < 5:
            result["reason"] = ["rolling test", i]
            return result
    periods = result["validation"] = []
    for a, z in [(12, 20), (20, 28), (28, 32)]:
        m = run(a, z)
        periods.append(m)
        result["reason"] = failed(m, 10 if a == 28 else 20)
        if result["reason"]:
            return result
    # 2025 is evaluated separately, never used to tune parameters.
    year = result["year"] = run(8, 20)
    result["reason"] = failed(year)
    if result["reason"]:
        return result
    regime = run(12, 32, regime_cut=cut)["regimes"]
    result["regimes"] = regime
    if any(
        regime.get(k, 0) <= 0 or regime.get(k + "_count", 0) < 10
        for k in ("high", "low")
    ):
        result["reason"] = ["volatility regimes"]
        return result
    m = result["combined"] = run(0, 32, bootstrap=True)
    result["reason"] = failed(m, 100)
    if result["reason"]:
        return result
    n = 31
    good = round(m["positive"] * n)
    result["adjusted_sign_p"] = min(
        1, trials * sum(math.comb(n, k) for k in range(good, n + 1)) / 2**n
    )
    if result["adjusted_sign_p"] > 0.05 or m["bootstrap"]["net05"] <= 0:
        result["reason"] = ["multiplicity/bootstrap"]
        return result
    result["stage"] = 4

    def summary(x):
        return {
            k: x[k]
            for k in ("pf", "net", "trades", "positive", "equity", "loss_run", "annual")
        }

    neighbors = result["neighbors"] = {
        ident(q): summary(run(12, 32, q)) for q in sorted(set(adjacent(p)), key=ident)
    }
    if any(failed(x, 50, 1.2) for x in neighbors.values()):
        result["reason"] = ["neighborhood"]
        return result
    result["stage"] = 5
    stress = result["stress"] = {}
    for spread, slip in itertools.product((None, 14, 18, 20, 25), (0, 2, 5, 10)):
        cost = replace(BASE, spread=spread, slip=slip)
        stress[str(cost)] = summary(run(12, 32, cost=cost))
    for cost in (replace(BASE, skip=7), Cost(12, 10, 10, 20, 25, 5)):
        stress[str(cost)] = summary(run(12, 32, cost=cost))
    if any(failed(x, 50, 1.2) for x in stress.values()):
        result["reason"] = ["stress"]
        return result
    result["stage"] = 6
    stability = min(min(1, x["pf"] / 2) for x in periods)
    robust = min(min(1, x["pf"] / 1.5) for x in [*neighbors.values(), *stress.values()])
    result["score"] = (
        30 * stability
        + 25 / (1 + m["equity"]["dd"] / 10)
        + 20 * m["positive"]
        + 15 * robust
        + 10 * min(1, m["average"] / 20)
    )
    result["capital"] = run(0, 32, capital=True)["capital"]
    result.update(
        stage=7, status="M1 approximate, pending independent review and MT5 Real Ticks"
    )
    return result
