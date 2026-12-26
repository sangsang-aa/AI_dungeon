import unittest
from unittest.mock import patch

import torch

from scripts import adr135_short as run
from scripts import adr135_short_report as report


class ShortComparison(unittest.TestCase):
    def test_matched_seeds_alternating_order(self):
        plan = list(run.plan())
        self.assertEqual(len(plan), 24)
        self.assertEqual(len(set(x[2] for x in plan)), 12)
        for i, (a, b) in enumerate(zip(plan[::2], plan[1::2])):
            self.assertEqual(a[1:], b[1:])
            self.assertEqual((a[0], b[0]), run.ARMS[::1 if i % 2 == 0 else -1])
            self.assertEqual(a[3], i < 8)
            self.assertEqual(a[4], i in (8, 10))

    def test_danger_comparison_is_within_state(self):
        class Policy:
            class observation_space:
                shape = (9, 68)

            def get_distribution(self, x):
                return self

            def mode(self):
                return torch.zeros((3, 2), dtype=torch.long)

        states = torch.ones((3, 9, 68))
        states[0, 1, 67] = .1
        states[1, :, 67] = .1
        move = torch.full((3, 9), 1/9)
        press = torch.full((3, 9), .01)
        press[0, 1] = .03
        press[1, :] = .1
        conditional = torch.stack((1-press, press), dim=2)
        with patch.object(report.j, "probabilities", return_value=(move, conditional)):
            result = report.risk(Policy(), states, True)
            self.assertEqual(result["mixed_states"], 1)
            self.assertAlmostEqual(result["near"], .03)
            self.assertAlmostEqual(result["far"], .01)
            self.assertAlmostEqual(result["joint_near"], (.03+8*.1)/27)
            self.assertEqual(float(states[0, 2, 67]), 1.)
