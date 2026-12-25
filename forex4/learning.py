"""Train-only preprocessing, bounded ML and independent signal ensemble."""

import numpy as np
from threadpoolctl import threadpool_limits
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.impute import SimpleImputer
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline
from features import Regimes, smc_signals, NAMES


class Models:
    def __init__(self, seed=41, depth=2, iterations=32, side=1):
        if depth not in (1, 2, 3) or not 1 <= iterations <= 64:
            raise ValueError("model resource budget")
        if side not in (-1, 1):
            raise ValueError("side")
        self.side = side
        self.seed = seed
        self.depth = depth
        self.iterations = iterations

    def fit(self, X, y):
        if len(X) < 100 or len(np.unique(y)) != 2:
            raise ValueError("insufficient ML sample")
        self.regimes = Regimes().fit(X)
        with threadpool_limits(limits=1):
            self.logistic = make_pipeline(
                SimpleImputer(strategy="median", keep_empty_features=True),
                StandardScaler(),
                LogisticRegression(C=0.1, max_iter=150, random_state=self.seed),
            ).fit(X, y)
            self.boost = HistGradientBoostingClassifier(
                max_depth=self.depth,
                max_iter=self.iterations,
                max_leaf_nodes=7,
                min_samples_leaf=30,
                l2_regularization=10,
                early_stopping=False,
                random_state=self.seed,
            ).fit(X, y)
        # Markov state = prior regime and confirmed M15 direction.
        self.transitions = {}
        states = self.states(X)
        for left, right in zip(states, states[1:]):
            row = self.transitions.setdefault(left, {})
            row[right] = row.get(right, 0) + 1
        self.table = {}
        prior = (np.sum(y) + 1) / (len(y) + 2)
        self.prior = prior
        for state, target in zip(self.states(X), y):
            wins, n = self.table.get(state, (0, 0))
            self.table[state] = (wins + int(target), n + 1)
        return self

    def states(self, X):
        return list(
            zip(
                self.regimes.transform(X).tolist(),
                np.sign(np.nan_to_num(X[:, NAMES.index("15_trend")]))
                .astype(int)
                .tolist(),
            )
        )

    def probabilities(self, X):
        with threadpool_limits(limits=1):
            a = self.logistic.predict_proba(X)[:, 1]
            b = self.boost.predict_proba(X)[:, 1]
        c = np.array(
            [
                (
                    (self.table[s][0] + 2 * self.prior) / (self.table[s][1] + 2)
                    if s in self.table
                    else self.prior
                )
                for s in self.states(X)
            ]
        )
        next_reward = []
        for state, current in zip(self.states(X), c):
            row = self.transitions.get(state, {})
            total = sum(row.values())
            estimate = (
                sum(
                    n * ((self.table[s][0] + 2 * self.prior) / (self.table[s][1] + 2))
                    for s, n in row.items()
                )
                / total
                if total
                else current
            )
            next_reward.append(estimate)
        smc = 0.5 + 0.1 * self.side * np.sign(smc_signals(X).sum(axis=1))
        return np.column_stack((a, b, np.asarray(next_reward), smc))


class Ensemble:
    def fit(self, probabilities, labels, regimes=None):
        p = np.clip(probabilities, 1e-6, 1 - 1e-6)
        y = np.asarray(labels)[:, None]
        if len(y) < 50:
            raise ValueError("ensemble calibration sample")
        loss = -np.mean(y * np.log(p) + (1 - y) * np.log(1 - p), axis=0)
        weights = np.exp(-loss * 3)
        self.weights = weights / weights.sum()
        self.by_regime = {}
        if regimes is not None:
            regimes = np.asarray(regimes)
            for regime in np.unique(regimes):
                mask = regimes == regime
                if mask.sum() < 50:
                    continue
                local = -np.mean(
                    y[mask] * np.log(p[mask]) + (1 - y[mask]) * np.log(1 - p[mask]),
                    axis=0,
                )
                w = np.exp(-3 * local)
                self.by_regime[int(regime)] = w / w.sum()
        return self

    def predict(self, p, regimes=None):
        p = np.asarray(p)
        if regimes is None:
            return p @ self.weights
        return np.array(
            [
                row @ self.by_regime.get(int(state), self.weights)
                for row, state in zip(p, regimes, strict=True)
            ]
        )
