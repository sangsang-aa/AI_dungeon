import unittest

import torch

from etg_gym.directed import LandingDistribution, DirectedDistribution
from etg_gym.roll_split import RollDirectionHead, SplitActions
from scripts.adr160_split import verify


def legacy(logits, locks=None):
    return LandingDistribution(logits, None if locks is None else torch.tensor(locks))


class SplitTests(unittest.TestCase):
    def test_batch_all_locks_and_actions(self):
        z = torch.randn(9, 17, generator=torch.Generator().manual_seed(11))
        old = legacy(z, list(range(9)))
        new = SplitActions.from_legacy(old)
        verify(old, new, old.mode())
        for t in (0., .25, 1.):
            trial = new.replace_roll(torch.randn(9, 8), t)
            torch.testing.assert_close(trial.joint()[:, :, 0], new.joint()[:, :, 0])
            torch.testing.assert_close(trial.joint()[:, :, 1].sum(1), new.joint()[:, :, 1].sum(1))
            self.assertTrue(torch.equal(trial.sample()[1:], old.mode()[1:]))
            self.assertEqual(trial.entropy()[1:].abs().sum().item(), 0.)

    def test_no_lock_argument_and_illegal_actions(self):
        old = legacy(torch.zeros(1, 17))
        new = SplitActions.from_legacy(old)
        verify(old, new, old.mode())
        self.assertEqual(new.log_prob(torch.tensor([[0, 1]])).item(), -torch.inf)
        for action in ([[9, 0]], [[-1, 0]], [[0, 2]], [[1, -1]], [[1., 1.]]):
            with self.assertRaises(ValueError):
                new.log_prob(torch.tensor(action))

    def test_all_locked(self):
        old = legacy(torch.full((2, 17), -3.), [4, 8])
        trial = SplitActions.from_legacy(old)
        verify(old, trial, old.mode())
        self.assertTrue(trial.branch[:, 1].isneginf().all())
        self.assertTrue(trial.roll.isfinite().all())
        self.assertEqual(trial.sample().tolist(), [[4, 0], [8, 0]])

    def test_direction_head_gradient_isolated(self):
        z = torch.zeros(2, 17, requires_grad=True)
        head = RollDirectionHead()
        obs = torch.zeros(2, 9, 71)
        obs[0, 3, 65] = 1.
        dist = SplitActions.from_legacy(legacy(z, [0, 2]))
        new = dist.replace_roll(head(obs))
        (-new.log_prob(torch.tensor([[3, 1], [2, 0]])).sum()).backward()
        self.assertIsNone(z.grad)
        self.assertTrue(head.weight.grad.isfinite().all())
        self.assertAlmostEqual(head.weight.grad[65].item(), -.875)

    def test_only_walk_and_locked_do_not_train_roll(self):
        head = RollDirectionHead()
        base = SplitActions.from_legacy(legacy(torch.zeros(2, 17), [0, 1]))
        dist = base.replace_roll(head(torch.randn(2, 9, 71)))
        dist.log_prob(torch.tensor([[2, 0], [1, 0]])).sum().backward()
        self.assertTrue((head.weight.grad == 0).all())

    def test_extreme_logits_have_finite_legal_logp(self):
        z = torch.zeros(2, 17)
        z[:, 0] = -500.
        z[0, 9:] = 500.
        z[1, 9:] = -500.
        new = SplitActions.from_legacy(legacy(z))
        self.assertTrue(new.log_prob(torch.tensor([[0, 0], [3, 1]])).isfinite().all())
        self.assertTrue(new.entropy().isfinite().all())
        self.assertTrue(new.branch.isfinite().all())

    def test_joint_mode_must_not_choose_branch_greedily(self):
        z = torch.zeros(1, 17)
        z[:, 0] = 1.
        z[:, 9:] = 5.
        new = SplitActions.from_legacy(legacy(z))
        self.assertGreater(new.branch[0, 1], new.branch[0, 0])
        self.assertEqual(new.mode().tolist(), [[0, 0]])

    def test_uniform_tie_and_partial_mixture(self):
        z = torch.zeros(1, 17)
        z[:, 6] = 10.
        z[:, 9:] = 8.
        old = SplitActions.from_legacy(legacy(z))
        reset = torch.zeros(1, 8)
        self.assertEqual(old.mode().tolist(), [[6, 1]])
        self.assertEqual(old.replace_roll(reset).mode().tolist(), [[1, 1]])
        partial = old.replace_roll(reset, .25)
        self.assertEqual(partial.mode().tolist(), [[6, 1]])
        torch.testing.assert_close(partial.roll.exp(), .75*old.roll.exp()+.25/8)

    def test_invalid_shape_and_fraction(self):
        with self.assertRaises(ValueError):
            SplitActions.from_legacy(DirectedDistribution(torch.zeros(1, 11), None))
        base = SplitActions.from_legacy(legacy(torch.zeros(1, 17)))
        for bad in (torch.zeros(1, 9), torch.full((1, 8), float("nan"))):
            with self.assertRaises(ValueError):
                base.replace_roll(bad)
        for t in (-.1, 1.1):
            with self.assertRaises(ValueError):
                base.replace_roll(torch.zeros(1, 8), t)
