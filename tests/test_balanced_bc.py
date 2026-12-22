import unittest

import numpy as np
import torch

from scripts.adr125_balanced_bc import factors, outcomes, paired


class BalancedBC(unittest.TestCase):
    def setUp(self):
        self.keep = torch.tensor([True, False, True, True, True, True, True, True])
        self.prev = torch.tensor([0, 0, 3, 1, 0, 2, 8, 8])
        self.target = torch.tensor([2, 0, 0, 4, 6, 0, 7, 8])
        self.scores = torch.tensor([1., 3., 4., 3., 3., 2., 99.])

    def test_separate_normalizers_and_mask(self):
        (base, pooled, trial), report = factors(self.keep, self.prev, self.target, self.scores)
        self.assertEqual(trial.tolist(), [1.5, 0., 3., 4., 4.5, 3., 2., 1.])
        self.assertFalse(torch.equal(pooled, trial))
        self.assertTrue(torch.equal(base.sum(), trial.sum()))
        self.assertEqual([v["trial_sum"] for v in report.values()], [6., 6., 6.])

    def test_scaling_only_stop_scores_does_not_affect_any_class(self):
        args = self.keep, self.prev, self.target
        original = factors(*args, self.scores)[0][-1]
        self.scores[[1, 4]] *= 10
        torch.testing.assert_close(factors(*args, self.scores)[0][-1], original)

    def test_paired_retains_opposite_changes(self):
        a = np.array([True, False, True, False])
        b = np.array([True, False, False, True])
        self.assertEqual(paired(a, b), dict(n=4, both=1, neither=1, lost=1, gained=1))

    def test_risky_direction_does_not_count_as_escape(self):
        prev = np.array([0, 0, 0, 2, 1])
        target = np.array([1, 1, 0, 2, 0])
        risk = prev == 0
        feasible = np.zeros((5, 9), dtype=bool)
        feasible[:3, 1] = True
        masks = dict(feasible_starts=(risk & (target != 0), feasible), start_risk=(risk, None))
        result = outcomes(np.array([2, 1, 0, 0, 0]), prev, target, masks)
        self.assertEqual(result["escape"].tolist(), [False, True])
        self.assertEqual(result["wait"].tolist(), [True])
        self.assertEqual(result["moving"].tolist(), [False])
        self.assertEqual(result["stop"].tolist(), [True])
