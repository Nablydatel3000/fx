import sys, unittest, tempfile, sqlite3, json
from pathlib import Path
from dataclasses import replace
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "forex_longterm"))
from market import Config
from broker import Broker
from economics import Window, differential, rank
from diagnostics import probabilities
from optimize import optimize
from storage import Store
from mega_audit import inventory, sha
from learning import Models
from features import NAMES

P = Config(
    tf=1, once=False, width=24, sl=200, rr=2, model="A", hold=2, carry=True, trail=100
)
R = Broker(
    daily_target=50,
    leverage=500,
    commission=0,
    slip=0,
    min_stop=0,
    swap_buy=0,
    swap_sell=0,
)


def bar(i, o=100000, h=None, l=None):
    return i, i, o, o if h is None else h, o if l is None else l, o, 0


class Economic(unittest.TestCase):
    def test_position_crosses_model_boundary(self):
        b = [bar(0), bar(1), bar(2), bar(3), bar(4)]
        windows = [
            Window(0, 2, ((0, 1),), P, 0),
            Window(2, 5, ((2, -1), (3, -1)), replace(P, hold=30), 2),
        ]
        tr, book, m = differential(b, windows, R)
        self.assertEqual(
            [(t.start, t.end, t.reason) for t in tr], [(0, 2, "A"), (3, 4, "boundary")]
        )
        self.assertEqual(book.balance, 1000)

    def test_no_reset_of_daily_target(self):
        b = [bar(0, h=100060), bar(1), bar(2, h=100060), bar(3)]
        windows = [Window(0, 2, ((0, 1),), P, 0), Window(2, 4, ((2, 1),), P, 2)]
        tr, book, m = differential(b, windows, R)
        self.assertEqual((len(tr), book.balance, m["target_days"]), (1, 1050, 1))

    def test_losses_not_reset(self):
        b = [bar(0, l=99800), bar(1), bar(2, h=100050), bar(3, h=100250)]
        w = [Window(0, 2, ((0, 1),), P, 0), Window(2, 4, ((2, 1),), P, 2)]
        tr, book, m = differential(b, w, R)
        self.assertEqual([x.pnl for x in tr], [-200, 250])
        self.assertEqual(m["balance_cents"], 1050)
        self.assertEqual(m["monthly_cents"], {"1970-01": 50})
        self.assertIsNone(m["worst_full_month_cents"])

    def test_stopout_prevents_later_windows(self):
        b = [bar(0, l=99000), bar(1), bar(2, h=100300), bar(3)]
        w = [Window(0, 2, ((0, 1),), P, 0), Window(2, 4, ((2, 1),), P, 2)]
        tr, book, m = differential(b, w, replace(R, deposit=150, leverage=1000))
        self.assertEqual((len(tr), m["stopouts"], m["balance_cents"]), (1, 1, 49))

    def test_margin_rejection_count(self):
        b = [bar(0), bar(1)]
        _, _, m = differential(
            b,
            [Window(0, 2, ((0, 1), (1, 1)), P, 0)],
            replace(R, leverage=100, commission=8),
        )
        self.assertEqual(
            (m["margin_rejections"], m["entry_attempts"], m["stopouts"]), (1, 1, 0)
        )

    def test_distribution(self):
        r = probabilities([0.1, 0.2, 0.3], [0, 0, 1])
        self.assertEqual(r["at_least_060"], 0)
        self.assertAlmostEqual(r["brier"], (0.01 + 0.04 + 0.49) / 3)
        self.assertEqual(sum(r["histogram"]), 3)

    def test_ranked_optimizer_not_raw_profit(self):
        with tempfile.TemporaryDirectory() as h:
            store = Store(h, {})

            def objective(c):
                return c["x"], dict(economic_rank=[int(c["x"] == 0), -c["x"]])

            winner, _ = optimize(
                store,
                objective,
                dict(x=[0, 1, 2]),
                budget=6,
                rank_field="economic_rank",
            )
            self.assertEqual(winner, {"x": 0})

            def error(c):
                raise AssertionError("cached trial repeated")

            self.assertEqual(
                optimize(
                    store,
                    error,
                    dict(x=[0, 1, 2]),
                    budget=6,
                    rank_field="economic_rank",
                )[0],
                winner,
            )
            store.close()

    def test_causal_future(self):
        b = [bar(0), bar(1, h=100030), bar(2), bar(3)]
        w = [Window(0, 4, ((0, 1),), replace(P, hold=1), 0)]
        before = differential(b, w, R)[0]
        b[3] = bar(3, o=200000, h=300000, l=100)
        self.assertEqual(differential(b, w, R)[0], before)
        with self.assertRaises(ValueError):
            differential(b, [Window(0, 4, (), P, 1)], R)

    def test_mega_snapshot(self):
        with tempfile.TemporaryDirectory() as h:
            path = Path(h) / "old.db"
            with sqlite3.connect(path) as db:
                db.execute("create table strategies(id text,profit real)")
                db.execute("insert into strategies values('x',999999)")
            digest = sha(path)
            report = inventory([h])
            self.assertEqual(sha(path), digest)
            table = report["roots"][0]["files"][0]["database"]["tables"][0]
            self.assertEqual(table["rows"], 1)
            self.assertNotIn("999999", json.dumps(report))

    def test_smc_direction(self):
        rng = np.random.default_rng(42)
        x = rng.normal(size=(250, len(NAMES))).astype("f4")
        y = (x[:, 0] > 0).astype(int)
        buy = Models(iterations=8, side=1).fit(x, y).probabilities(x)
        sell = Models(iterations=8, side=-1).fit(x, y).probabilities(x)
        np.testing.assert_allclose(buy[:, 3] + sell[:, 3], 1)

    def test_empty_and_idle_calendar(self):
        b = [bar(0), bar(1440), bar(2880)]
        _, book, m = differential(b, [Window(0, 3, (), P, 0)], R)
        self.assertEqual((book.day, m["trades"], m["balance_cents"]), (2, 0, 1000))

    def test_outer_data_cannot_change_training_partitions(self):
        from partitions import economic_partition

        t = np.arange(0, 40 * 1440, 15)
        available = t + 60
        valid = np.ones(len(t), dtype=bool)
        cutoff = 28 * 1440
        train = np.flatnonzero((t < 21 * 1440) & (available < 21 * 1440))
        first = economic_partition(t, available, valid, train, cutoff)
        changed = available.copy()
        changed[t >= cutoff] += 100000
        valid[t >= cutoff] = False
        second = economic_partition(t, changed, valid, train, cutoff)
        for left, right in zip(first, second):
            np.testing.assert_equal(left, right)
        self.assertTrue(np.all(available[first[0]] < t[first[1]].min()))
        self.assertTrue(np.all(available[first[1]] < t[first[2]].min()))
        self.assertLess(t[first[2]].max(), cutoff)

    def test_gap_cannot_restore_capital(self):
        b = [bar(0, l=99800), bar(1), bar(1440, h=100060), bar(1441)]
        windows = [Window(0, 2, ((0, 1),), P, 0), Window(2, 4, ((2, 1),), P, 2)]
        trades, book, m = differential(b, windows, R)
        self.assertEqual([x.pnl for x in trades], [-200, 50])
        self.assertEqual(book.balance, 850)
        self.assertEqual(m["target_days"], 1)

    def test_full_month_flags_include_zero_month(self):
        from datetime import datetime, timezone

        def minute(s):
            return (
                int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp())
                // 60
            )

        t = minute("2024-01-01")
        end = minute("2024-03-01") - 1
        b = [bar(t), bar(end)]
        _, _, m = differential(b, [Window(0, 2, (), P, 0)], R)
        self.assertEqual(m["monthly_cents"], {"2024-01": 0, "2024-02": 0})
        self.assertEqual(m["worst_full_month_cents"], 0)
        self.assertTrue(all(m["complete_months"].values()))

    def test_historical_diagnostic_integrity(self):
        from diagnostics import historical
        import hashlib

        with tempfile.TemporaryDirectory() as h:
            folder = Path(h)
            file = folder / "p.csv"
            file.write_text("probability,outcome\n0.1,0\n0.2,1\n")
            report = dict(
                manifest=dict(
                    code="e250a15f23f9c42a8bb414fbaf77dd4c7f0495126bc9ba913a4c6bd807e51d3d"
                ),
                folds=[
                    dict(
                        fold=0,
                        weights=[1],
                        predictions="p.csv",
                        predictions_sha256=hashlib.sha256(
                            file.read_bytes()
                        ).hexdigest(),
                    )
                ],
            )
            (folder / "first-run.json").write_text(json.dumps(report))
            self.assertEqual(historical(folder)["aggregate"]["n"], 2)
            file.write_text("changed")
            with self.assertRaisesRegex(ValueError, "integrity"):
                historical(folder)
