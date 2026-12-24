import sys, unittest
from pathlib import Path
from dataclasses import replace
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "forex_longterm"))
from broker import Broker
from strategy import Strategy
from execution import reference, fast, replay
from monthly_metrics import summary, stability, profit


def minute(s):
    return int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp()) // 60


def bar(t, o=100000, h=None, l=None, c=None):
    return (
        t,
        t,
        o,
        h if h is not None else o,
        l if l is not None else o,
        c if c is not None else o,
        0,
    )


R = Broker(commission=0, slip=0, min_stop=0, swap_buy=0, swap_sell=0, leverage=500)
P = Strategy(sl=200, rr=4, trail=0)


class Monthly(unittest.TestCase):
    def pair(self, b, events, p=P, r=R):
        a, left = replay(reference, b, events, p, r)
        right, book = replay(fast, b, events, p, r)
        self.assertEqual(a, right)
        self.assertEqual(vars(left), vars(book))
        return a, book

    def test_no_daily_limit(self):
        b = [bar(0, h=100800), bar(1, h=100800)]
        trades, book = self.pair(b, [(0, 1), (1, 1)])
        self.assertEqual([x.pnl for x in trades], [800, 800])
        self.assertEqual(book.targets, 0)

    def test_no_profit_cap(self):
        t, book = self.pair([bar(0), bar(1, o=101000)], [(0, 1)])
        self.assertEqual(t[0].pnl, 1000)

    def test_daily_still_explicit(self):
        trades, book = self.pair(
            [bar(0, h=100800), bar(1, h=100800)],
            [(0, 1), (1, 1)],
            r=replace(R, daily_target=50),
        )
        self.assertEqual([x.pnl for x in trades], [50])
        self.assertEqual(book.targets, 1)

    def test_month_equity_not_hidden_loss(self):
        jan = minute("2025-01-31T23:59")
        feb = minute("2025-02-01")
        last = minute("2025-02-28T23:59")
        b = [bar(jan, c=99950, l=99950), bar(feb, 99950), bar(last, 100100)]
        trades, book = self.pair(b, [(0, 1)])
        m = summary(b, trades, book, minute("2025-01-01"), last)
        self.assertEqual(m["monthly_cents"], {"2025-01": -50, "2025-02": 150})
        self.assertEqual(m["realized_monthly_cents"], {"2025-01": 0, "2025-02": 100})
        self.assertEqual(m["positive_full_months"], 1)
        self.assertEqual(m["negative_full_months"], 1)

    def test_trailing_custom_second_stage(self):
        p = replace(P, trail=100, trail2_trigger=250, trail2_distance=30)
        b = [
            bar(0, h=100220, c=100200),
            bar(1, o=100200, h=100260, c=100240),
            bar(2, o=100240, l=100220),
        ]
        trades, _ = self.pair(b, [(0, 1)], p)
        self.assertEqual(trades[0].changes, ((0, 100120), (1, 100230)))
        self.assertEqual(trades[0].pnl, 230)

    def test_minimum_capital_replay(self):
        b = [bar(0, l=99900), bar(1, o=99900), bar(2, o=100200)]
        p = replace(P, sl=100, model="A", hold=1)
        trades, book = self.pair(b, [(0, 1), (1, 1)], p, replace(R, deposit=1000000))
        again, _ = self.pair(
            b, [(0, 1), (1, 1)], p, replace(R, deposit=book.required_capital_cents)
        )
        self.assertEqual(trades, again)

    def test_rr_range(self):
        for rr in (2, 3, 4, 5, 8):
            self.assertEqual(Strategy(rr=rr).rr, rr)
        with self.assertRaises(ValueError):
            Strategy(rr=1)

    def test_future_changes_do_not_change_closed_trades(self):
        b = [bar(i, h=100900) for i in range(5)]
        a, _ = self.pair(b, [(0, 1), (3, 1)])
        b[3] = bar(3, l=99000)
        later, _ = self.pair(b, [(0, 1), (3, 1)])
        self.assertEqual(a[0], later[0])
