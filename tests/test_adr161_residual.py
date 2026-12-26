import unittest

import torch

from etg_gym.directed import LandingDistribution
from etg_gym.roll_residual import ResidualRollHead, SplitActions
from scripts.adr161_residual import sample_check


def policy(z, locks=None):
    return SplitActions.from_legacy(LandingDistribution(z, locks))


class ResidualTests(unittest.TestCase):
    def setUp(self):
        self.head = ResidualRollHead()
        self.obs = torch.zeros(2, 9, 71)
        self.obs[:, 3, 65] = 1.
        self.z = torch.zeros(2, 17)
        self.z[:, 1] = 3.
        self.base = policy(self.z)

    def test_exact_start_nonuniform(self):
        dist = self.head.distribution(self.obs, self.base)
        torch.testing.assert_close(dist.joint(), self.base.joint(), atol=1e-12, rtol=0)
        self.assertTrue(torch.equal(self.base.mode(), dist.mode()))
        self.assertGreater(dist.roll[0, 0], dist.roll[0, 2])

    def test_synthetic_positive_and_negative_step(self):
        for sign in (1., -1.):
            head = ResidualRollHead()
            opt = torch.optim.SGD(head.parameters(), lr=.1)
            actions = torch.tensor([[3, 1], [3, 1]])
            old = head.distribution(self.obs, self.base)
            reference = old.log_prob(actions).detach()
            loss = -sign*(old.log_prob(actions)-reference).exp().mean()
            loss.backward()
            opt.step()
            new = head.distribution(self.obs, self.base)
            self.assertTrue(((new.log_prob(actions)-reference)*sign > 0).all())
            self.assertTrue(torch.equal(old.joint()[:, :, 0], new.joint()[:, :, 0]))
            torch.testing.assert_close(old.joint().sum(1), new.joint().sum(1))

    def test_zero_direction_gradient_for_walk_and_locks(self):
        z = self.z.clone().requires_grad_()
        x = self.obs.clone().requires_grad_()
        dist = self.head.distribution(x, policy(z, torch.tensor([0, 4])))
        dist.log_prob(torch.tensor([[3, 0], [4, 0]])).sum().backward()
        self.assertTrue((self.head.weight.grad == 0).all())
        self.assertIsNone(z.grad)
        self.assertIsNone(x.grad)
        self.assertEqual(dist.sample()[1].tolist(), [4, 0])

    def test_no_gradient_through_prior_or_observation(self):
        prior = SplitActions(self.base.branch, self.base.walk,
                             self.base.roll.clone().requires_grad_())
        x = self.obs.clone().requires_grad_()
        trial = self.head.distribution(x, self.base, prior=prior, temperature=2.)
        trial.log_prob(torch.tensor([[3, 1], [3, 1]])).sum().backward()
        self.assertIsNone(prior.roll.grad)
        self.assertIsNone(x.grad)
        self.assertGreater(self.head.weight.grad[65], 0.)

    def test_sample_and_replay_must_use_same_prior(self):
        raw = policy(torch.zeros_like(self.z))
        obs = self.obs
        new = self.head.distribution(obs, self.base, prior=raw)
        replay = self.head.distribution(obs, self.base, prior=raw)
        sample_check(new, replay, self.base)
        self.assertTrue(torch.equal(self.base.joint()[:, :, 0], new.joint()[:, :, 0]))
        action = torch.tensor([[3, 1], [1, 1]])
        self.assertTrue(((new.log_prob(action)-self.base.log_prob(action)).abs() > .1).all())

    def test_temperature_affects_only_frozen_prior(self):
        with torch.no_grad():
            self.head.weight[65] = .75
        for t in (1., 1.5, 2.):
            trial = self.head.distribution(self.obs, self.base, temperature=t)
            self.assertAlmostEqual(float((trial.roll[0, 0]-trial.roll[0, 2]).detach()), 3/t-.75, places=5)

    def test_invalid_temperature_shapes_locks_and_nan(self):
        for t in (0., .5, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                self.head.distribution(self.obs, self.base, temperature=t)
        with self.assertRaises(ValueError):
            self.head.distribution(self.obs, self.base, prior=policy(self.z, torch.tensor([1, 0])))
        with self.assertRaises(ValueError):
            self.head.distribution(self.obs[:1], self.base)
        self.obs[0, 1, 0] = float("nan")
        with self.assertRaises(ValueError):
            self.head.distribution(self.obs, self.base)

    def test_local_sampling_preserves_correction_on_both_rows(self):
        with torch.no_grad():
            self.head.weight[65] = .4
        flag = torch.tensor([True, False])
        dist = self.head.distribution(self.obs, self.base, temperature=1.5, explore=flag)
        default = self.head.distribution(self.obs, self.base)
        hot = self.head.distribution(self.obs, self.base, temperature=1.5)
        self.assertTrue(torch.equal(dist.roll[0], hot.roll[0]))
        self.assertTrue(torch.equal(dist.roll[1], default.roll[1]))
        for i in range(2):
            grad, = torch.autograd.grad(dist.roll[i, 2], self.head.weight, retain_graph=True)
            self.assertGreater(float(grad[65]), 0.)
        with self.assertRaises(ValueError):
            self.head.distribution(self.obs, self.base, explore=flag[:, None])

    def test_identical_rows_cannot_change_odds(self):
        self.obs.zero_()
        self.obs[:, 1:, 11] = .6
        trial = self.head.distribution(self.obs, self.base)
        trial.log_prob(torch.tensor([[2, 1], [3, 1]])).sum().backward()
        self.assertLess(float(self.head.weight.grad.norm()), 1e-6)
