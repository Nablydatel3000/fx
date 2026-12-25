"""One independent evaluation per declared new-data period, frozen before access."""

from storage import identity


def evaluate_once(store, start, end, used_until, frozen, evaluator):
    if start <= used_until or end <= start:
        raise ValueError("holdout overlaps used data")
    # Period-key reservation also rejects a different parameter set on the same data.
    key = f"holdout:{start}:{end}"
    if store.get(key) is not None:
        raise ValueError("holdout already consumed")
    store.artifact(key, dict(status="reserved", frozen=identity(frozen)))
    result = evaluator(frozen)
    store.artifact(key + ":result", dict(status="completed", result=result))
    return result
