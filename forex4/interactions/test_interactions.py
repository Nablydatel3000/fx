import unittest
import numpy as np
from .features import generate
from .experiment import passage

class Interactions(unittest.TestCase):
    def test_completed_features_causal_and_plan_unique(self):
        n=9000;rng=np.random.default_rng(42);o=(100000+np.cumsum(rng.integers(-15,16,n))).astype('i4')
        a=dict(utc=np.arange(n,dtype='i4'),server=np.arange(n,dtype='i4'),open=o.copy(),close=o.copy(),high=o+30,low=o-30,spread=np.full(n,14,dtype='i4'))
        before=generate(a);cut=6000
        for k in ('open','close','high','low'):a[k][cut:]+=100000
        after=generate(a)
        self.assertEqual(len(before),56);self.assertEqual(len(set(x['id'] for x in before)),56)
        for left,right in zip(before,after):
            np.testing.assert_array_equal(left['indices'][left['indices']<=cut],right['indices'][right['indices']<=cut])

    def test_rr_passage_ambiguity_gap_open_and_timeout(self):
        row=lambda t,o,h,l:(t,t,o,h,l,o,14)
        for rows,expected in [([row(0,1000,1110,940),row(1,1000,1000,1000)],'ambiguous'),
                              ([row(0,1000,1000,1000),row(1,1110,1120,900),row(2,1000,1000,1000)],'win'),
                              ([row(0,1000,1000,1000),row(3,1200,1200,1200),row(4,1200,1200,1200)],'unknown'),
                              ([row(0,1000,1000,1000),row(1,1000,1000,1000),row(2,1000,1000,1000),row(3,1000,1000,1000)],'timeout')]:
            self.assertEqual(passage(rows,[0],1,50,2,horizon=2)[expected],1)

    def test_nonoverlap_is_only_statistical_sampling(self):
        rows=[(i,i,1000,1000,1000,1000,14) for i in range(10)]
        self.assertEqual(passage(rows,[0,1,2,3],1,50,2,horizon=2)['n'],2)
