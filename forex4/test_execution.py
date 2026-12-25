import sys, unittest, random
from pathlib import Path
from dataclasses import replace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "forex_longterm"))
from market import Config
from broker import Broker, Book
from execution import reference, fast, replay


def bar(i, o=100000, h=None, l=None, s=0):
    return i, i, o, o if h is None else h, o if l is None else l, o, s


P = Config(tf=1, sl=200, rr=2, model="C", carry=True, trail=100, once=False, width=24)
R = Broker(
    daily_target=50,
    commission=0,
    slip=0,
    min_stop=0,
    swap_buy=0,
    swap_sell=0,
    leverage=500,
)


class Execution(unittest.TestCase):
    def pair(self, b, events, p=P, r=R):
        a, left = replay(reference, b, events, p, r)
        right, book = replay(fast, b, events, p, r)
        self.assertEqual(a, right)
        self.assertEqual(vars(left), vars(book))
        return a

    def test_daily(self):
        tr = self.pair(
            [bar(0, h=100060), bar(1, h=100060), bar(1440, h=100060)],
            [(0, 1), (1, 1), (2, 1)],
        )
        self.assertEqual(
            [(t.start, t.pnl, t.reason) for t in tr],
            [(0, 50, "daily_target"), (1440, 50, "daily_target")],
        )

    def test_no_trade_count_limit(self):
        b = [bar(i, h=100020) for i in range(5)]
        tr = self.pair(b, [(i, 1) for i in range(5)], replace(P, model="A", hold=1))
        self.assertEqual(len(tr), 3)

    def test_cumulative(self):
        b = [bar(0, l=99800), bar(1, h=100250), bar(2, h=100300)]
        tr = self.pair(b, [(0, 1), (1, 1), (2, 1)])
        self.assertEqual([x.pnl for x in tr], [-200, 250])

    def test_margin_stopout(self):
        self.assertFalse(
            self.pair([bar(0)], [(0, 1)], r=replace(R, leverage=100, commission=8))
        )
        r = replace(R, deposit=150, leverage=1000)
        (t,) = self.pair([bar(0, l=99000), bar(1)], [(0, 1), (1, 1)], r=r)
        self.assertEqual((t.reason, t.pnl), ("stopout", -101))

    def test_costs_sell_gap(self):
        r = replace(R, commission=8, slip=2)
        (t,) = self.pair([bar(0, l=99924, s=14)], [(0, -1)], r=r)
        self.assertEqual((t.pnl, t.reason), (50, "daily_target"))
        (t,) = self.pair([bar(0), bar(1, o=98000)], [(0, 1)], r=r)
        self.assertEqual(t.reason, "stopout")

    def test_swaps(self):
        r = replace(R, swap_buy=5, swap_sell=-3, daily_target=500)
        b = [bar(0), bar(1440)]
        self.assertEqual(self.pair(b, [(0, 1)], r=r)[0].swaps, 5)
        self.assertEqual(self.pair(b, [(0, -1)], r=r)[0].swaps, -3)

    def test_random(self):
        rng = random.Random(44)
        n = 0
        for k in range(1200):
            x = 100000
            b = []
            for j in range(80):
                x += rng.randrange(-80, 81)
                b.append(
                    bar(
                        j * 30,
                        x,
                        x + rng.randrange(170),
                        x - rng.randrange(170),
                        rng.randrange(30),
                    )
                )
            r = replace(
                R,
                leverage=rng.choice([100, 200, 500]),
                deposit=rng.choice([1000, 300, 150]),
                commission=rng.randrange(12),
                slip=rng.randrange(5),
                swap_buy=rng.randrange(-3, 6),
                swap_sell=rng.randrange(-3, 6),
            )
            p = replace(
                P,
                model=rng.choice("ABCDEFG"),
                hold=rng.choice([30, 60, 120]),
                trail=rng.choice([0, 100]),
                carry=bool(k % 2),
            )
            events = [(j, rng.choice([-1, 1])) for j in range(0, 80, 3)]
            n += len(self.pair(b, events, p, r))
        print("Forex4 differential 1200 runs trades", n)
