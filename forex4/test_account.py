import unittest
from account import Account
class Accounts(unittest.TestCase):
 def test_insufficient_margin(self):
  a=Account(100,.5)
  self.assertFalse(a.enter(1,1.1,0))
  self.assertTrue(a.stopped)
 def test_target_is_cumulative(self):
  a=Account(500,.5)
  self.assertTrue(a.enter(1,1.1,.1))
  a.settle(-.2)
  self.assertEqual(a.observe(1.1,.6),'hold')
  self.assertEqual(a.observe(1.1,.7),'daily_target')
  self.assertFalse(a.enter(1,1.1,0))
  self.assertTrue(a.enter(2,1.1,0))
 def test_stopout_precedes_target(self):
  a=Account(500,.5)
  a.enter(1,1.1,0)
  self.assertEqual(a.observe(1.1,-9),'stopout')
  self.assertFalse(a.enter(2,1.1,0))
