import unittest

import torch

from scripts.adr124_keyframe_bc import checks, weights


class KeyframeBC(unittest.TestCase):
    def test_switch_budget_mask_and_denominator(self):
        keep = torch.tensor([True, False, True, True])
        change = torch.tensor([False, False, True, True])
        base, trial = weights(keep, change, torch.tensor([8., 1., 3.]))
        self.assertEqual(base.tolist(), [1., 0., 3., 3.])
        self.assertEqual(trial.tolist(), [1., 0., 1.5, 4.5])
        lp = torch.ones(4, requires_grad=True)
        (-(lp*trial).mean()).backward()
        torch.testing.assert_close(lp.grad, -trial/4)

    def test_bad_history_weights_rejected(self):
        for bad in (0., -1., float("nan"), float("inf")):
            with self.assertRaises(AssertionError):
                weights(torch.tensor([True]), torch.tensor([True]), torch.tensor([bad]))

    def test_escape_improvement_does_not_override_stop_regression(self):
        groups = dict(hold_move=dict(predicted_stop=1), hold_stop=dict(correct=2),
                      move_to_stop=dict(correct=1))
        base = dict(feasible_starts=1, moved_while_human_waited=0, groups=groups)
        trial = dict(base, feasible_starts=2, groups=dict(groups, move_to_stop=dict(correct=0)))
        self.assertFalse(checks(base, base)["escape"])
        self.assertTrue(checks(base, trial)["escape"])
        self.assertFalse(checks(base, trial)["stop"])
