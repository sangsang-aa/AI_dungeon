import unittest

import torch

from etg_gym.roll_split import SplitActions
from scripts.adr170_weight import GROUPS, contributions, place, reweight, screen
from scripts.adr170_window import adjust


class WeightTests(unittest.TestCase):
    def setUp(self):
        self.d = SplitActions(torch.tensor([[.8, .2]], dtype=torch.double).log(),
                              torch.zeros(1, 9, dtype=torch.double).log_softmax(1),
                              torch.zeros(1, 8, dtype=torch.double).log_softmax(1))
        self.z = torch.zeros_like(self.d.roll)

    def test_location_versus_gate(self):
        changed = self.z.clone()
        changed[0, 0] = 4
        changed -= changed.mean(1, keepdim=True)
        out = place(self.d, self.z, self.z, changed)
        self.assertTrue(torch.equal(out["local"].branch, self.d.branch))
        self.assertGreater(float(out["joint"].branch[0, 1].exp()), .2)
        self.assertTrue(torch.equal(out["local"].roll, out["joint"].roll))

    def test_raw_and_locked(self):
        for d in place(self.d, self.z, self.z, self.z).values():
            torch.testing.assert_close(d.joint(), self.d.joint())
        self.d.branch[0, 1] = -torch.inf
        with self.assertRaises(ValueError):
            place(self.d, self.z, self.z, self.z)

    def test_overlap_zero_and_common_offset(self):
        for d in adjust(self.d, self.z, -1., 8.).values():
            torch.testing.assert_close(d.joint(), self.d.joint())
        out = adjust(self.d, self.z+.5, 0., 8.)
        torch.testing.assert_close(out["local"].joint(), self.d.joint())
        self.assertGreater(float(out["joint"].branch[0, 1].exp()), .9)
        with self.assertRaises(ValueError):
            adjust(self.d, self.z-1., 0., 8.)

    def test_column_groups_and_competitor_change(self):
        self.assertEqual(sorted(i for ids in GROUPS.values() for i in ids), list(range(71)))
        x = torch.zeros((9, 71))
        x[1, 68] = x[2, 69] = x[3, 70] = 1
        before = torch.zeros(71)
        after = torch.zeros(71)
        before[69] = 1.
        after[68], after[70] = 2., 3.
        s = contributions(x, 1, before, after, dict(rival=2, margin=-1.), dict(rival=3, margin=-1.))
        self.assertEqual((s["fixed_change"], s["switch"]), (3., -3.))
        scores = reweight(x[None], after, "window")[0]
        self.assertEqual(float(scores[0]-scores[2]), 1997.)

    def test_contact_and_quiet_veto(self):
        v = dict(counts=dict(evaluation=2, contact=0, stop=1), threat=dict(stops=2),
                 quiet=dict(rolls=0, mean=.1))
        self.assertTrue(screen(v, v))
        self.assertFalse(screen(dict(v, counts=dict(v["counts"], contact=1)), v))
        self.assertFalse(screen(dict(v, quiet=dict(rolls=0, mean=.11)), v))
