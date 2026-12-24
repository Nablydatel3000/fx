"""Finite Bayesian stages, deterministic proposals, train-only objective."""

import math
import numpy as np
from scipy.special import ndtr
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import Matern, WhiteKernel
from threadpoolctl import threadpool_limits


def optimize(store, objective, space, budget=12, seed=41):
    if not 1 <= budget <= 64:
        raise ValueError("explicit finite stage budget 1..64 required")
    names = sorted(space)
    rng = np.random.default_rng(seed)
    seen = set()
    X = []
    scores = []
    configs = []
    for step in range(budget):
        proposals = []
        vectors = []
        for _ in range(128):
            config = {k: space[k][int(rng.integers(len(space[k])))] for k in names}
            key = tuple(config[k] for k in names)
            if key in seen:
                continue
            proposals.append(config)
            vectors.append(
                [space[k].index(config[k]) / max(1, len(space[k]) - 1) for k in names]
            )
        if not proposals:
            break
        choice = 0
        if len(X) >= 4:
            with threadpool_limits(limits=1):
                gp = GaussianProcessRegressor(
                    kernel=Matern(nu=1.5) + WhiteKernel(noise_level=1e-4),
                    optimizer=None,
                    normalize_y=True,
                    random_state=seed,
                ).fit(X, scores)
                mean, sd = gp.predict(vectors, return_std=True)
            sd = np.maximum(sd, 1e-8)
            gain = mean - max(scores) - 0.005
            z = gain / sd
            ei = gain * ndtr(z) + sd * np.exp(-z * z / 2) / math.sqrt(2 * math.pi)
            choice = int(np.argmax(ei))
        config = proposals[choice]
        vector = vectors[choice]
        key = tuple(config[k] for k in names)
        seen.add(key)
        cached = store.trial(config)
        if cached is None:
            score, body = objective(config)
            if not np.isfinite(score):
                raise ValueError("objective")
            store.save(config, score, body)
        else:
            score, body = cached
        X.append(vector)
        scores.append(score)
        configs.append(config)
    if not configs:
        raise ValueError("no trials")
    return configs[int(np.argmax(scores))], dict(
        trials=len(configs), best_train_score=max(scores)
    )
