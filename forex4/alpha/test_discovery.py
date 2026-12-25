import unittest, tempfile, time
from pathlib import Path
import numpy as np
from .data import frames, quotes, contiguous_end, LEVELS
from .kernel import build, hits
from .discovery import level_metrics
from .statistics import inference, holm_adjust, block_bootstrap
from .asof import Record, align, first_release
from first_passage import label


def data(n=200):
    rng = np.random.default_rng(42)
    o = 100000 + np.cumsum(rng.integers(-30, 31, n))
    t = np.arange(n, dtype="i4")
    t[80:] += 3
    return dict(
        utc=t,
        server=t.copy(),
        open=o.astype("i4"),
        high=(o + rng.integers(0, 100, n)).astype("i4"),
        low=(o - rng.integers(0, 100, n)).astype("i4"),
        close=o.astype("i4"),
        spread=np.full(n, 14, dtype="i4"),
        ticks=np.full(n, 20, dtype="i4"),
    )


class Discovery(unittest.TestCase):
    def test_kernel_against_independent_labels(self):
        a = data()
        idx = np.array([0, 20, 50, 78, 79, 80, 150, 198], dtype="u4")
        frame = dict(indices=idx, atr=np.full(len(idx), 50.0))
        bars = [
            tuple(
                int(a[k][i])
                for k in ("utc", "server", "open", "high", "low", "close", "spread")
            )
            for i in range(len(a["utc"]))
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            binary = build(root)
            for side in (-1, 1):
                found = hits(binary, a, frame, side, root / f"hits{side}.bin")
                _, _, op, entry = quotes(a, idx, side)
                for h in (1, 5, 30):
                    complete = contiguous_end(a["utc"])[idx] - idx >= h
                    for j, i in enumerate(idx):
                        group = np.array([j], dtype="u4")
                        result = level_metrics(
                            found, group, idx, entry, op, h, complete, frame["atr"]
                        )
                        for k, level in enumerate(LEVELS[:11]):
                            expected = label(
                                bars, int(i), side, level, h, 8, 2, 5, 5
                            ).result
                            key = {
                                "win": "win_first",
                                "loss": "loss_first",
                                "ambiguous": "ambiguous",
                                "timeout": "timeout",
                                "missing": "unknown",
                                "censored": "unknown",
                            }[expected]
                            self.assertEqual(
                                result[k][key],
                                1,
                                (side, h, int(i), level, expected, result[k]),
                            )
                found._mmap.close()

    def test_features_use_only_closed_bars(self):
        a = data(900)
        f = frames(a, 5)
        row = 30
        i = int(f["indices"][row])
        a["high"][i:] += 100000
        a["low"][i:] -= 100000
        a["close"][i:] += 99999
        other = frames(a, 5)
        for name in f["categories"]:
            np.testing.assert_equal(
                f["categories"][name][: row + 1], other["categories"][name][: row + 1]
            )
        np.testing.assert_equal(f["atr"][: row + 1], other["atr"][: row + 1])

    def test_incomplete_bars(self):
        a = data(40)
        for k in a:
            a[k] = np.delete(a[k], 2)
        f = frames(a, 5)
        self.assertNotIn(4, f["indices"])
        self.assertEqual(len(frames(a, 1440)["indices"]), 0)

    def test_block_dependence(self):
        values = np.r_[np.ones(100), -np.ones(100)]
        result = inference(values, np.arange(200), 200)
        self.assertGreater(result["se"], values.std() / np.sqrt(200))
        self.assertEqual(
            block_bootstrap(values, np.arange(200), 200, repeats=50),
            block_bootstrap(values, np.arange(200), 200, repeats=50),
        )
        self.assertTrue(np.all(holm_adjust([0.01, 0.04, 0.5]) >= [0.01, 0.04, 0.5]))

    def test_availability_and_revisions(self):
        first = Record(1, 2, 10.0, "initial", "CPI")
        revision = Record(1, 20, 99.0, "revision", "CPI")
        self.assertEqual(first_release([revision, first]), [first])
        self.assertEqual(
            align([1, 2, 19, 20], [revision, first], 100),
            [None, first, first, revision],
        )
        self.assertEqual(align([200], [first], 10), [None])

    def test_no_fake_significance_without_variance(self):
        r = inference(np.ones(1000), np.repeat(np.arange(100), 10), 100)
        self.assertEqual(r["pvalue"], 1.0)

    def test_cost_accounting_and_rollover(self):
        from .data import cumulative_swap
        a=data(20)
        # Wednesday 23:59 -> Thursday 00:00: triple rollover.
        a['utc']=np.arange(7*1440-1,7*1440+19,dtype='i4')
        a['server']=a['utc'].copy()
        a['spread']=np.arange(14,34,dtype='i4')
        i=np.array([0],dtype='u4')
        swap=cumulative_swap(a['server'],5)
        self.assertEqual(int(swap[1]-swap[0]),15)
        for side in (-1,1):
            _,_,op,entry=quotes(a,i,side)
            spread=int(a['spread'][0] if side==1 else a['spread'][1])
            manual=side*int(a['open'][1]-a['open'][0])-spread-8-4-15
            self.assertEqual(int(op[1]-entry[0]),manual)

    def test_unconfirmed_last_bar_not_used_for_hits(self):
        a=data(20); a['last_bar_closed']=False
        a['high'][-1]=200000
        a['low'][-1]=0
        idx=np.array([19],dtype='u4')
        frame=dict(indices=idx,atr=np.array([50.]))
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            result=hits(build(root),a,frame,1,root/'last.bin')
            self.assertTrue(np.all(result==65535))
            result._mmap.close()

    def test_walk_forward_never_reads_test_for_selection(self):
        from .validation import walk_forward
        months=tuple(f'2024-{m:02}' for m in range(1,10))
        def row(key,mean):
            return dict(id=key,monthly={m:dict(n=100,mean_net_points=mean) for m in months})
        rows=[row('A',1),row('B',2)]
        initial=walk_forward(rows,months)
        self.assertEqual(initial[0]['id'],'B')
        rows[0]['monthly'][months[7]]['mean_net_points']=999999
        rows[1]['monthly'][months[7]]['mean_net_points']=-999999
        changed=walk_forward(rows,months)
        self.assertEqual(changed[0]['id'],initial[0]['id'])
        self.assertEqual(changed[1]['id'],initial[1]['id']) # embargo excludes month8
        self.assertNotIn(initial[0]['test'],initial[0]['train'])
        self.assertEqual(initial[0]['embargo'],months[6])

    def test_price_only_raw_and_normalized_levels(self):
        a=data()
        a['spread'][:]=0
        idx=np.array([0,20,78,79,80,150,198],dtype='u4')
        frame=dict(indices=idx,atr=np.full(len(idx),50.))
        bars=[tuple(int(a[k][i]) for k in ('utc','server','open','high','low','close','spread'))
              for i in range(len(a['utc']))]
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for side in (-1,1):
                result=hits(build(root),a,frame,side,root/f'raw{side}.bin',price_only=True)
                for h in (1,5,30):
                    complete=contiguous_end(a['utc'])[idx]-idx>=h
                    for j,i in enumerate(idx):
                        metrics=level_metrics(result,np.array([j],dtype='u4'),idx,
                                              side*a['open'][idx],side*a['open'],h,complete,frame['atr'])
                        for k,level in enumerate((*LEVELS[:11],25,50,100)):
                            expected=label(bars,int(i),side,level,h,0,0,0,0).result
                            key={'win':'win_first','loss':'loss_first','ambiguous':'ambiguous',
                                 'timeout':'timeout','missing':'unknown','censored':'unknown'}[expected]
                            self.assertEqual(metrics[k][key],1,(side,h,j,k,expected))
                result._mmap.close()

    def test_price_extrema_independent_slices(self):
        from .price_paths import extrema
        a=data()
        idx=np.array([0,20,90,120],dtype='u4')
        for side in (-1,1):
            for h in (1,2,5,30):
                up,down=extrema(a,idx,side,h)
                for j,i in enumerate(idx):
                    high=a['high'][i:i+h] if side==1 else -a['low'][i:i+h]
                    low=a['low'][i:i+h] if side==1 else -a['high'][i:i+h]
                    self.assertEqual(up[j],high.max()-side*a['open'][i])
                    self.assertEqual(down[j],low.min()-side*a['open'][i])
