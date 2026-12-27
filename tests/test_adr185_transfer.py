"""Geometry checks for a frozen course policy. No checkpoint required."""
import unittest
import numpy as np
import torch

from scripts.adr185_transfer import intervals, observe, ORIGIN, row, trial, inputs


class Transfer(unittest.TestCase):
    def test_continuous_overlap(self):
        spans = intervals(np.array([[0.,2.],[.6,2.]]),np.array([0.,-4.]))
        self.assertEqual(spans,[(.375,.625)])
        self.assertEqual(intervals(np.array([[0.,0.]]),np.zeros(2)),[(0.,1.)])

    def test_walkable_diagonal_and_cardinal(self):
        for d in range(1,9):
            wall = trial(None,d,5.5,"solid",5.75,5.)
            gap = trial(None,d,5.5,"gap",5.75,5.)
            self.assertEqual(wall["end"],"hit")
            self.assertEqual(gap["end"],"arrived_clean")
            self.assertFalse(gap["contact"])

    def test_early_arrival_is_not_crossing(self):
        self.assertEqual(trial(None,1,3.5,"gap",7.5,3.)["end"],"not_crossed")

    def test_speed_visible_before_compression(self):
        normal = np.array([0.,1.])
        pts = row("solid",normal,4.)
        a,b = [observe(pts,-v*normal,ORIGIN,0.,[1,0,.275,.0375,1,0,0]) for v in (3.,8.)]
        self.assertFalse(np.array_equal(a["shots"],b["shots"]))
        self.assertTrue(torch.equal(inputs(a),inputs(b)))

    def test_window_unknown_is_separate(self):
        class OneRoll:
            def distribution(self,obs):
                first = obs["goal"][2] > .2
                return torch.distributions.Categorical(probs=torch.eye(17)[9 if first else 0])
        self.assertEqual(trial(OneRoll(),1,5.5,"solid",4.,3.)["end"],"unknown_window")
        self.assertEqual(trial(OneRoll(),1,5.5,"solid",4.,5.)["end"],"arrived_clean")
