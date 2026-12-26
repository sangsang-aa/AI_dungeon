import unittest

import torch

from etg_gym.roll_split import SplitActions
from scripts.adr173_report import deterministic, explain, screen


class ReportTests(unittest.TestCase):
    def test_three_limits(self):
        prob = torch.tensor([[.9, .1], [.6, .4], [.6, .4]], dtype=torch.double)
        walk = torch.tensor([[.5]+[.5/8]*8]*3, dtype=torch.double)
        roll = torch.tensor([[.125]*8, [.125]*8, [.93]+[.01]*7], dtype=torch.double)
        result = explain(SplitActions(prob.log(), walk.log(), roll.log()))
        self.assertEqual([result[k] for k in ("frames", "gate", "spread", "selected")], [3, 1, 1, 1])
        self.assertAlmostEqual(result["mass_sum"], .9)

    def test_no_hint_or_locked(self):
        rows = [dict(obs=[[1.]*71]*9), dict(lock=2)]
        self.assertEqual(deterministic(None, rows, {"hint": 0})["frames"], 0)
        with self.assertRaisesRegex(ValueError, "Hint frame mismatch"):
            deterministic(None, rows, {"hint": 1})

    def test_screen_requires_both_modes_and_strict_idle_limit(self):
        d = dict(episodes=2, full=2, starts=24, idle=20, damage=1.,
                 stop_hits=0, contacts=0, effective=1)
        self.assertTrue(screen(d, d))
        for field, value in (("stop_hits", 1), ("contacts", 1), ("damage", 1.5),
                             ("full", 1), ("effective", 0), ("idle", 22)):
            self.assertFalse(screen(d, dict(d, **{field: value})))
