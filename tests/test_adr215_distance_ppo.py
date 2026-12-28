import unittest
import torch
from scripts import adr215_distance_ppo as d


class TrialTest(unittest.TestCase):
    def test_design(self):
        p = d.plan()
        self.assertEqual(sum(bool(i["sides"]) for i in p[:64]),16)
        self.assertEqual(sum(bool(i["sides"]) for i in p[64:]),6)
        self.assertTrue(all(i["seed"] is None for i in p[64:]))
        self.assertEqual(p,d.plan())

    def test_duplicate(self):
        loss = dict(call=1,amount=.5,source=None)
        with self.assertRaises((RuntimeError,ValueError,AssertionError)):
            d.debit({},[loss,loss],.5)

    def test_real_roll(self):
        home = d.Path("artifacts/adr211_explore/run01/B/train/04")
        folder = home/str(d.read(home/"accepted.json")["attempt"])
        rows = torch.load(folder/"choices.pt",weights_only=True)
        base,zero = d.ledger(folder,rows,0.)
        self.assertTrue(d.same(base,rows))
        _,mid = d.ledger(folder,rows,.25)
        _,high = d.ledger(folder,rows,.5)
        self.assertLess(high["sums"]["extra"],0)
        self.assertAlmostEqual(high["sums"]["extra"],2*mid["sums"]["extra"])
        self.assertGreater(high["sums"]["roll_body"],0)
        self.assertGreater(high["sums"]["crossed"],0)
        for roll in high["rolls"]:
            if roll["damage"]:
                self.assertLess(roll["net"],0)
            else:
                self.assertEqual(roll["extra"],0)
