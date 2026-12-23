import unittest, tempfile, zipfile, random, itertools
from pathlib import Path
from dataclasses import replace
from market import *
from engines import *
from analysis_fx import *
from runner import connect, save, report
from research import configs, ident, screen, calendar_split
import time

T = minute("2025-01-01T14:00")
P = Config(tf=1, hold=30, sl=200, trail=0, model="C")
R = Cost(0, 0, 0, 0)


def bar(i, x=0, h=None, l=None, c=None, s=0):
    return (T + i, T + i, *[100000 + (x if v == None else v) for v in (x, h, l, c)], s)


class Tests(unittest.TestCase):
    def runpair(self, b, p=P, r=R, d=1):
        a = list(reference(b, [(0, d)], p, r))
        self.assertEqual(a, list(fast(b, [(0, d)], p, r)))
        return a[0]

    def test_prices(self):
        self.assertEqual(self.runpair([bar(0, h=500, l=-300)]).pnl, -200)
        self.assertEqual(self.runpair([bar(0, h=400)]).pnl, 400)
        self.assertEqual(self.runpair([bar(0, l=-420, s=20)], d=-1).pnl, 400)
        self.assertEqual(self.runpair([bar(0, h=180, s=20)], d=-1).pnl, -200)
        for d in (-1, 1):
            self.assertEqual(
                self.runpair([bar(0, s=15)], r=Cost(8, 2, 5, 10), d=d).pnl, -27
            )
        self.assertEqual(self.runpair([bar(0), bar(1, -300)]).pnl, -300)

    def test_midnight(self):
        self.assertEqual(self.runpair([bar(0), bar(570)]).reason, "calendar")
        self.assertEqual(
            self.runpair([bar(0), bar(600)], replace(P, carry=True), Cost()).swaps, 15
        )
        self.assertEqual(self.runpair([bar(0), bar(20)]).reason, "boundary")

    def test_trailing(self):
        p = replace(P, trail=100)
        a = self.runpair(
            [
                bar(0, h=110, l=-50, c=100),
                bar(1, 110, 220, 50, 200),
                bar(2, 170, 180, 100),
            ],
            p,
        )
        self.assertEqual(a.changes, ((T, 100010), (T + 1, 100160)))
        self.assertEqual(a.pnl, 160)
        self.assertEqual(a.end, T + 2)

    def test_models(self):
        for model, x, why in [
            ("A", 10, "A"),
            ("B", 20, "B"),
            ("C", -1, "boundary"),
            ("D", 0, "D"),
            ("D", 1, "boundary"),
            ("E", 1, "E"),
            ("E", 0, "boundary"),
            ("F", 0, "F"),
            ("G", 0, "G"),
            ("G", 10, "SL"),
        ]:
            a = self.runpair(
                [bar(0), bar(30, x), bar(31, 2, l=-10)], replace(P, model=model)
            )
            self.assertEqual(a.reason, why, model)
        self.assertEqual(
            self.runpair(
                [bar(0), bar(30, 2), bar(31, -5)],
                replace(P, model="G"),
                Cost(0, 0, 0, 5),
            ).reason,
            "G_limit",
        )
        self.assertEqual(
            self.runpair(
                [bar(0, 0, 150, 0, 140), bar(30, 125), bar(31, 125)],
                replace(P, model="B", trail=100),
            ).reason,
            "boundary",
        )

    def test_control(self):
        for d in (-1, 1):
            b = [
                bar(i - 630, d * (i // 30 * 10 if i < 600 else 150)) for i in range(631)
            ]
            self.assertEqual(list(signals(b, Config(), 0, len(b))), [(630, d)])
            self.assertFalse(list(signals(b[:120] + b[121:], Config(), 0, 630)))
            self.assertFalse(list(signals(b, Config(start=10), 0, len(b))))
            self.assertFalse(list(signals(b, Config(), 1, len(b))))

    def test_future(self):
        b = [bar(i, i * 10) for i in range(150)]
        p = replace(P, family="momentum", once=False)

        def past(rows):
            e = list(signals(rows, p, 0, len(rows)))
            return [x for x in e if x[0] < 100], [
                x for x in fast(rows, e, p) if x.end < T + 100
            ]

        self.assertTrue(past(b)[1])
        self.assertEqual(
            past(b), past(b[:100] + [bar(i, -500) for i in range(100, 150)])
        )

    def test_draw(self):
        curve = Draw()
        for i, x in enumerate((2, -4, 2, 5, 0, -3)):
            curve.add(i, x)
        self.assertEqual((curve.dd, curve.since, curve.recovery), (8, 4, 1))
        b = [bar(i, i * 10) for i in range(60)]
        m = evaluate(
            b,
            replace(P, family="momentum"),
            R,
            [(0, 60)],
            ["2025-01", "2025-02"],
            True,
            True,
        )
        self.assertEqual(m["average"], 1.90)
        self.assertEqual(m["balance"]["dd"], 0)
        self.assertEqual(m["equity"]["floor"], 0)
        self.assertEqual(len(m["capital"]), 4)

    def test_margin(self):
        a = Margin(32, 0.5)
        a.update(T, 0, 100000, "entry", 0)
        self.assertEqual(a.rows[20]["failure"][1], "insufficient")
        a.update(T + 1, -36, 100000, "low", 0)
        self.assertEqual(a.rows[50]["failure"], [T + 1, "stop-out"])
        a.update(T + 2, 500, 100000, "exit", 0)
        self.assertEqual(a.rows[50]["peak"], 50)

    def test_import(self):
        header = "DATE TIME OPEN HIGH LOW CLOSE TICKVOL VOL SPREAD\n"
        line = "2024.12.31 23:59:00 1 1 1 1 2 0 15\n"
        after = "2025.01.01 00:01:00 1 1 1 1 2 0 10\n"
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "data"
            for sep in ("\t", ",", ";"):
                with zipfile.ZipFile(f, "w") as archive:
                    archive.writestr("b.csv", (header + line + after).replace(" ", sep))
                b, meta = load(f, "Europe/Helsinki", "fixture")
                self.assertEqual(meta["audit"]["missing"], 1)
                self.assertEqual(b[0][1] - b[0][0], 120)
            for invalid in [
                line + line,
                after + line,
                line[:-4],
                line.replace("23:59:00", "23:59:01"),
                line.replace("2024.12.31 23:59", "2025.03.30 03:30"),
                line.replace("2024.12.31 23:59", "2025.10.26 03:30"),
            ]:
                f.write_text((header + invalid).replace(" ", ","))
                with self.assertRaises(ValueError):
                    load(f, "Europe/Helsinki", "test")

    def test_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            db, lock = connect(home, "seed")
            with self.assertRaises(BlockingIOError):
                connect(home, "seed")
            row = dict(id="one", stage=2, score=None, tests=1, reason=["sample"])
            save(db, 0, row)
            db.close()
            lock.close()
            db, lock = connect(home, "seed")
            self.assertEqual(dict(db.execute("select * from meta"))["checkpoint"], "1")
            report(db, home, time.monotonic())
            db.close()
            lock.close()
        self.assertEqual(
            list(itertools.islice(configs(), 100)),
            list(itertools.islice(configs(), 100)),
        )

    def test_random(self):
        rng = random.Random(921)
        total = 0
        for i in range(3000):
            x = 0
            rows = []
            for j in range(90):
                x += rng.randint(-90, 90)
                rows.append(
                    bar(
                        j * 10,
                        x,
                        x + rng.randrange(160),
                        x - rng.randrange(160),
                        x,
                        rng.randrange(40),
                    )
                )
            p = replace(
                P,
                once=False,
                model=rng.choice("ABCDEFG"),
                trail=rng.choice([0, 50, 75, 100, 125, 150, 200]),
                carry=i % 2,
                rr=rng.choice((2, 3)),
                threshold=rng.choice([1, 10, 20, 30, 50]),
                hold=rng.choice([30, 45, 60, 90, 120, 150, 180, 240]),
                sl=rng.choice([100, 200, 300]),
            )
            events = [(j, rng.choice([-1, 1])) for j in range(0, 90, 4)]
            cost = Cost(
                rng.randrange(15),
                rng.randrange(11),
                rng.randrange(10),
                rng.randrange(25),
                rng.choice([None, 14, 25]),
                rng.choice([0, 7]),
            )
            trades = list(reference(rows, events, p, cost))
            self.assertEqual(trades, list(fast(rows, events, p, cost)), i)
            total += len(trades)
        print("3000 differential runs, trades:", total)

    def test_periods(self):
        b = []
        for y in range(2024, 2027):
            for m in range(1, 13):
                t = minute(f"{y}-{m:02}-01")
                b.append((t, t, 1, 1, 1, 1, 0))
        period = calendar_split(b)
        self.assertEqual(len(period(28, 32)[1]), 3)
        m = evaluate(b, P, R, *period(0, 32))
        self.assertTrue(m["annual"]["2025"]["complete"])
        self.assertFalse(m["annual"]["2026"]["complete"])
        self.assertEqual(screen(b, period, P, 100)["stage"], 2)

    def test_windows(self):
        b = [bar(595 + i, 10 * i) for i in range(45)]
        p = replace(P, start=23, width=2, family="momentum")
        self.assertTrue(list(signals(b, p, 0, len(b))))
        for f in rules:
            q = replace(p, family=f)
            self.assertTrue(all(i >= 21 for i, d in signals(b, q, 0, len(b))))

    def test_net_stop(self):
        t = self.runpair(
            [bar(0), bar(30, 50), bar(31, 40, l=0)], replace(P, model="G"), Cost()
        )
        self.assertEqual((t.changes, t.pnl), (((T + 30, 100012),), 0))

    def test_trade_marks(self):
        marks = []
        b = [bar(0, h=150, l=-1, c=10), bar(1, 10, h=20, l=-80)]
        list(fast(b, [(0, 1)], P, R, mark=lambda *x: marks.append(x)))
        curve = Draw()
        for t, x, _, _ in marks:
            curve.add(t, x)
        self.assertEqual(curve.dd, 230)

    def test_equivalence(self):
        p = replace(P, once=False, carry=True, trail=100)
        b = [bar(i, 0, h=25, l=-5) for i in range(15)]
        self.assertEqual(len(list(fast(b, [(0, 1), (1, -1)], p, R))), 1)
        self.assertEqual(self.runpair([bar(0, 0, 500, -300)], p, R, -1).reason, "SL")

    def test_checkpoint_atomic(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as h:
            db, lock = connect(Path(h), "run1")
            row = dict(id="a", stage=1, score=None)
            save(db, 0, row)
            with self.assertRaises(sqlite3.IntegrityError):
                save(db, 1, row)
            self.assertEqual(dict(db.execute("select * from meta"))["checkpoint"], "1")
            db.close()
            lock.close()

    def test_pipeline_wiring(self):
        from unittest.mock import patch

        def fixture(*args, **kwargs):
            return dict(
                regimes=dict(high=10, low=10, high_count=20, low_count=20),
                trades=150,
                net=100,
                pf=2,
                positive=1,
                annual={},
                bootstrap=dict(net05=5),
                equity=dict(dd=5),
                loss_run=2,
                average=8,
                capital={},
            )

        with patch("research.evaluate", fixture):
            row = screen([], lambda a, z: ([], []), P, 22332)
            self.assertEqual(row["stage"], 7)
            self.assertEqual(len(row["stress"]), 22)
            self.assertTrue(0 < row["score"] <= 100)

    def test_seal(self):
        from holdout import reserve

        with tempfile.TemporaryDirectory() as h:
            f = Path(h) / "data"
            f.write_text("test")
            reserve(h, f, [])
            with self.assertRaises(FileExistsError):
                reserve(h, f, [])

    def test_synthetic_control_comparison(self):
        from research import compare

        b = [bar(i - 630, i // 30 * 10 if i < 600 else 150) for i in range(631)]
        self.assertEqual(compare(b, Config(), 0, len(b)), 1)

    def test_bad_ohlc_and_units(self):
        with tempfile.TemporaryDirectory() as h:
            f = Path(h) / "bad.csv"
            for prices in ("1,0.9,0.8,1", "1,1,1,1.000001", "1,1,1,1.1"):
                f.write_text(
                    "DATE,TIME,OPEN,HIGH,LOW,CLOSE,TICKVOL,VOL,SPREAD\n2025.01.01,00:00:00,"
                    + prices
                    + ",2,0,14\n"
                )
                with self.assertRaises(ValueError):
                    load(f, "UTC", "test")

    def test_no_reentry_and_g_fallback(self):
        rows = [bar(0), bar(30, 2), bar(31, -5)]
        a = self.runpair(rows, replace(P, model="G"), Cost(0, 0, 0, 5))
        self.assertEqual((a.end, a.pnl), (T + 31, -5))
        rows = [bar(0, h=500), bar(1, h=500)]
        self.assertEqual(len(list(fast(rows, [(0, 1), (1, 1)], P, R))), 1)

    def test_daily_export(self):
        import json

        with tempfile.TemporaryDirectory() as h:
            home = Path(h)
            db, lock = connect(home, "fixture")
            for i in range(5):
                save(
                    db,
                    i,
                    dict(
                        id=str(i),
                        stage=7,
                        score=i,
                        tests=2,
                        config={},
                        status="fixture",
                    ),
                )
            data = json.loads(report(db, home, time.monotonic()))
            self.assertEqual([x["score"] for x in data["top"]], [4, 3, 2])
            self.assertEqual(len(json.loads((home / "candidates.json").read_text())), 5)
            db.close()
            lock.close()

    def test_f_manual_fills(self):
        # Expected values from hand ledger; each engine checked separately.
        p = replace(P, model="F")
        costs = Cost(8, 2, 5, 10)
        cases = [
            # BUY entry 100017, Bid trigger 100028, exit 100026
            (
                1,
                [
                    bar(0, s=15),
                    bar(29, h=80),
                    bar(30, h=27),
                    bar(31, h=28),
                    bar(32, 40),
                ],
                costs,
                (31, 100026, 1, "F", 53),
            ),
            # SELL entry 99998, Ask trigger 99987, Bid 99967 at spread 20
            (
                -1,
                [bar(0, s=15), bar(30, l=-32, s=20), bar(31, l=-33, s=20)],
                costs,
                (31, 99989, 1, "F", 1),
            ),
            # Stop wins ambiguous adverse/favorable paths, including a TP touch.
            (1, [bar(0), bar(30, l=-200, h=400)], R, (30, 99800, -200, "SL", 0)),
            (-1, [bar(0), bar(30, h=200, l=-2)], R, (30, 100200, -200, "SL", 0)),
            # Threshold precedes further TP on continuous favorable move.
            (1, [bar(0), bar(30, h=410)], R, (30, 100001, 1, "F", 1)),
            (1, [bar(0), bar(35, 12, l=-205)], R, (35, 100012, 12, "F", 12)),
            (1, [bar(0), bar(35, 420)], R, (35, 100420, 420, "TP", 420)),
            # Wednesday rollover adds 15. Bid threshold = 2+2+8+15+1.
            (
                1,
                [bar(0), bar(600, h=27), bar(601, h=28)],
                costs,
                (601, 100026, 1, "F", 1),
            ),
            (
                1,
                [bar(0), bar(29, h=10), bar(30, h=0, c=-1, l=-1)],
                R,
                (30, 99999, -1, "boundary", 10),
            ),
        ]
        for engine in (reference, fast):
            for d, rows, cost, expected in cases:
                with self.subTest(engine=engine.__name__, expected=expected):
                    (trade,) = engine(rows, [(0, d)], replace(p, carry=True), cost)
                    self.assertEqual(
                        (trade.end - T, trade.exit, trade.pnl, trade.reason, trade.mfe),
                        expected,
                    )

    def test_f_marks_end_at_trigger(self):
        marks = []
        list(
            fast(
                [bar(0), bar(30, h=180, c=160)],
                [(0, 1)],
                replace(P, model="F"),
                R,
                mark=lambda *args: marks.append(args),
            )
        )
        self.assertEqual(max(x[1] for x in marks), 1)
        self.assertEqual(marks[-1][3], "exit")

    def test_expansion_barrier_and_resume(self):
        from runner import pipeline
        from unittest.mock import patch
        import json

        with tempfile.TemporaryDirectory() as h:
            db, lock = connect(Path(h), "test")

            def meta():
                return dict(db.execute("select * from meta"))

            def period(i, j):
                self.assertEqual((i, j), (0, 12))
                return [(0, 42)], ["training"]

            visited = []

            def train(b, p, r, windows, months):
                self.assertNotIn("frozen", meta())
                self.assertEqual(windows, [(0, 42)])
                visited.append(ident(p))
                return dict(
                    positive=0.9,
                    equity=dict(dd=1 + abs(p.k - 120)),
                    pf=2,
                    net=5,
                    trades=40,
                    annual={},
                )

            validations = []

            def validate(b, period, p, trials, cut, trained):
                self.assertIn("frozen", meta())
                validations.append(ident(p))
                return dict(
                    stage=3,
                    id=ident(p),
                    score=None,
                    reason=["validation"],
                    tests=2,
                    train=trained,
                    config=vars(p),
                )

            def interrupt():
                if len(visited) == 3:
                    raise InterruptedError

            args = (db, [], period, 0)
            with patch("runner.evaluate", train), patch("runner.screen", validate):
                with self.assertRaises(InterruptedError):
                    pipeline(*args, interrupt, [P])
                self.assertFalse(validations)

                def stop_validation():
                    if len(validations) == 1:
                        raise InterruptedError

                with self.assertRaises(InterruptedError):
                    pipeline(*args, stop_validation, [P])
                frozen = meta()["frozen"]
                with patch("runner.discover", side_effect=AssertionError):
                    pipeline(*args, lambda: None, [P])
                    pipeline(*args, lambda: None, [P])
                self.assertEqual(meta()["frozen"], frozen)
                self.assertEqual(meta()["checkpoint"], "complete")
                self.assertEqual(visited, validations)
                self.assertEqual(len(set(visited)), len(visited))
                self.assertIn(ident(replace(P, k=120)), visited)
                self.assertTrue(
                    any(
                        json.loads(body)["generation"] >= 2
                        for body, in db.execute("select body from results")
                    )
                )
            with db:
                db.execute("update development set eligible=0 where seq=1")
            with self.assertRaisesRegex(RuntimeError, "changed training roster"):
                pipeline(*args, lambda: None, [P])
            db.close()
            lock.close()

    def test_no_expansion_on_bad_training(self):
        from research import discover

        seen = []

        def probe(p, generation, parent):
            seen.append((p, generation, parent))
            return dict(trades=2, net=1, pf=3, positive=1)

        discover(probe, [P])
        self.assertEqual(seen, [(P, 0, None)])

    def test_control_audit(self):
        from fxpro_audit import audit, diagnostics, check_control

        with tempfile.TemporaryDirectory() as h:
            folder = Path(h)
            rows = [
                bar(i - 630, i // 30 * 10 if i < 600 else 150, s=14) for i in range(631)
            ]
            result = check_control(rows, folder)
            self.assertEqual(result["signals"], {1: 1})
            self.assertEqual(result["trades"], 1)
            rows.append(bar(61, s=110))
            report = diagnostics(rows, folder)
            self.assertEqual(report["above100"], 1)
            self.assertEqual(report["gaps"]["minutes"], 60)
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                audit(folder / "ledger.csv", "UTC", folder / "invalid")

    def test_control_gap_and_dst(self):
        from fxpro_audit import check_control, diagnostics

        with tempfile.TemporaryDirectory() as h:
            rows = [
                bar(i - 630, i // 30 * 10 if i < 600 else 150, s=14) for i in range(631)
            ]
            rows.append(bar(3, 150, s=101))
            control = check_control(rows, Path(h))
            self.assertEqual(control["flagged_position_minutes"], 1)
            self.assertEqual(control["trades_across_gaps"][0]["missing"], 2)
            friday = minute("2025-03-28T20:59")
            monday = minute("2025-03-30T21:00")
            bars = [
                (friday, friday + 120, 1, 1, 1, 1, 14),
                (monday, monday + 180, 1, 1, 1, 1, 14),
            ]
            info = diagnostics(bars, Path(h))
            self.assertEqual(info["friday_last_bar_new_york"], {"16:59": 1})
            self.assertEqual(info["gaps"]["minutes"], 2880)

    def test_execution_audit_b_once(self):
        from execution_audit import verify, P as control

        rows = [bar(0, h=150, c=120), bar(120, 100), bar(121, 60), bar(570, 60)]
        (trade,) = fast(rows, [(0, 1)], control, R)
        self.assertEqual(
            (trade.reason, trade.end, trade.pnl), ("calendar", T + 570, 60)
        )
        result = verify(rows, 0, trade, R)
        self.assertEqual(result["b_check"][1:], [100, 50])
        with self.assertRaises(ValueError):
            verify(rows, 0, trade._replace(changes=()), R)
        rows = [bar(0, h=100, c=70), bar(120, 60), bar(121, 120)]
        (trade,) = fast(rows, [(0, 1)], control, R)
        self.assertEqual((trade.reason, trade.pnl), ("B", 60))
        self.assertEqual(verify(rows, 0, trade, R)["b_check"][2], 0)

    def test_execution_missing_minute(self):
        from execution_audit import gap_analysis

        rows = [bar(i - 630, i // 30 * 10 if i < 600 else 150) for i in range(631)]
        del rows[4]
        report, extra = gap_analysis(rows)
        self.assertEqual(report["gaps"]["minutes"], 1)
        self.assertEqual(extra, [(629, 1)])
        del rows[28]  # missing first M30 close, diagnostic must refuse it
        self.assertFalse(gap_analysis(rows)[1])
