import unittest
from first_passage import label,purged

def bar(t,o=100000,h=100000,l=100000,s=0):return t,t,o,h,l,o,s
class Labels(unittest.TestCase):
 def test_costs_buy_sell(self):
  b=[bar(0,h=100063,s=10)]
  self.assertEqual(label(b,0,1,50,5,0,2).result,'censored')
  b=[bar(0,h=100064,s=10)]
  self.assertEqual(label(b,0,1,50,5,0,2).result,'win')
  b=[bar(0,l=99936,s=10)]
  self.assertEqual(label(b,0,-1,50,5,0,2).result,'win')
 def test_ambiguity_gap(self):
  self.assertEqual(label([bar(0,h=100050,l=99950)],0,1,50,5,0,0).result,'ambiguous')
  self.assertEqual(label([bar(0),bar(2,h=100100)],0,1,50,5,0,0).result,'missing')
 def test_purge_and_future(self):
  b=[bar(0,h=100050),bar(1)]
  x=label(b,0,1,50,5,0,0)
  self.assertEqual(x,label(b[:1]+[bar(1,h=200000)],0,1,50,5,0,0))
  self.assertFalse(list(purged([x],1)))
  self.assertEqual(list(purged([x],2)),[x])
 def test_horizon_excludes_boundary(self):
  self.assertEqual(label([bar(0),bar(1,h=100100)],0,1,50,1,0,0).result,'timeout')
