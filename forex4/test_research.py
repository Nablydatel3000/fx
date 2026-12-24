import unittest, tempfile
from pathlib import Path
import numpy as np
from features import generate, Regimes, NAMES, smc_signals
from validation import folds, block_bootstrap
from statistics_fx import holm, conditional
from first_passage import label
from storage import Store
from optimize import optimize
from learning import Models, Ensemble


class Research(unittest.TestCase):
    def bars(self, n):
        return [
            (i, i, 100000 + i, 100010 + i, 99990 + i, 100005 + i, 14) for i in range(n)
        ]

    def test_no_future_features(self):
        b = self.bars(1500)
        left = list(generate(b, [700, 720]))
        b[720] = (720, 720, 200000, 300000, 1, 1, 999)
        right = list(generate(b, [700, 720]))
        np.testing.assert_equal(left[1][1], right[1][1])
        np.testing.assert_equal(left[0][1], right[0][1])
        self.assertTrue(np.isfinite(left[1][1][NAMES.index("240_body")]))

    def test_smc_and_regime(self):
        X = np.zeros((100, len(NAMES)), dtype=np.float32)
        X[:, NAMES.index("15_volatility")] = np.arange(100)
        model = Regimes().fit(X[:60])
        before = model.thresholds.copy()
        model.transform(X[60:])
        np.testing.assert_equal(before, model.thresholds)
        X[0, NAMES.index("15_sweep")] = 1
        self.assertEqual(smc_signals(X)[0, 0], 1)

    def test_walk_purge(self):
        t = np.arange(1000)
        a = t + 30
        f = list(folds(t, a, 300, 100, 100))
        self.assertTrue(f)
        for x in f:
            self.assertLess(a[x.train].max(), t[x.calibration].min())
            self.assertLess(a[x.calibration].max(), t[x.test].min())
            self.assertFalse(set(x.train) & set(x.test))

    def test_resume_optimizer(self):
        with tempfile.TemporaryDirectory() as h:
            store = Store(h, {"source": "fixture"})
            with self.assertRaises(BlockingIOError):
                Store(h, {})
            calls = []

            def score(c):
                calls.append(c)
                return -((c["x"] - 3) ** 2), {}

            result = optimize(store, score, {"x": list(range(8))}, budget=6)
            count = len(calls)
            store.close()
            store = Store(h, {"source": "fixture"})
            self.assertEqual(
                optimize(store, score, {"x": list(range(8))}, budget=6), result
            )
            self.assertEqual(count, len(calls))
            store.close()
            with self.assertRaises(ValueError):
                Store(h, {"source": "different"})

    def test_learning(self):
        rng = np.random.default_rng(42)
        X = rng.normal(size=(500, len(NAMES))).astype("f4")
        y = (X[:, 0] > 0).astype(int)
        a = Models(iterations=8).fit(X[:300], y[:300])
        b = Models(iterations=8).fit(X[:300], y[:300])
        p = a.probabilities(X[300:])
        np.testing.assert_equal(p, b.probabilities(X[300:]))
        self.assertEqual(p.shape, (200, 4))
        e = Ensemble().fit(p[:100], y[300:400], a.regimes.transform(X[300:400]))
        self.assertTrue(np.all((e.predict(p) >= 0) & (e.predict(p) <= 1)))

    def test_statistics(self):
        rows = [label(self.bars(60), 0, 1, 30, 30, 0, 0)]
        stats = conditional(rows, ["group"], 100)
        self.assertEqual(stats["group"]["opportunities"], 1)
        self.assertEqual(holm([0.001, 0.9, 0.03]), [0])
        self.assertEqual(block_bootstrap([10, -20, 30]), block_bootstrap([10, -20, 30]))

    def test_missing_at_horizon(self):
        b = self.bars(1) + [(10, 10, 100000, 100000, 100000, 100000, 14)]
        self.assertEqual(label(b, 0, 1, 50, 5, 0, 0).result, "missing")

    def test_holdout_consumed_on_failure(self):
        from sealed import evaluate_once

        with tempfile.TemporaryDirectory() as h:
            store = Store(h, {})
            with self.assertRaises(RuntimeError):
                evaluate_once(
                    store,
                    100,
                    200,
                    99,
                    {},
                    lambda c: (_ for _ in ()).throw(RuntimeError()),
                )
            with self.assertRaises(ValueError):
                evaluate_once(store, 100, 200, 99, {"changed": 1}, lambda c: {})
            with self.assertRaises(ValueError):
                evaluate_once(store, 99, 200, 99, {}, lambda c: {})
            store.close()

    def test_no_feature_revisions(self):
        b = self.bars(1500)
        prefix = list(generate(b, range(720, 1000, 20)))
        for i in range(1000, len(b)):
            b[i] = (i, i, 5, 8, 2, 6, 14)
        suffix = list(generate(b, range(720, 1000, 20)))
        for left, right in zip(prefix, suffix):
            np.testing.assert_equal(left[1], right[1])

    def test_cache_identity(self):
        from storage import identity

        self.assertEqual(identity({"a": 1, "b": 2}), identity({"b": 2, "a": 1}))
        self.assertNotEqual(identity({"a": 1}), identity({"a": 2}))

    def test_completed_horizon_before_gap(self):
        b = [
            (0, 0, 100000, 100000, 100000, 100000, 0),
            (1, 1, 100000, 100000, 100000, 100000, 0),
            (10, 10, 100000, 100000, 100000, 100000, 0),
        ]
        result = label(b, 0, 1, 50, 2, 0, 0)
        self.assertEqual((result.result, result.available_at), ("timeout", 2))
