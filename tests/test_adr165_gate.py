from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import torch

from etg_gym.roll_gate import (DirectionLoop, GateLoop, SplitActions,
                               kl_parts, shift_gate)
from etg_gym.roll_loop import state_equal
from etg_gym.roll_trial import DirectionSample, DirectionTrial
from scripts.adr164_loop import SyntheticClient


class GateTests(unittest.TestCase):
    def setUp(self):
        self.actor = GateLoop("distance", horizon=2.8)
        self.head = self.actor.learner.head
        self.x = torch.rand(4, 9, 71, generator=torch.Generator().manual_seed(165))
        self.base = self.actor.base(self.x, [0, 3, 0, 8], False)

    def test_initial_distribution_and_locks(self):
        for train in (False, True):
            loop = DirectionLoop("distance")
            old = loop.trial.distribution(loop.learner.head, self.x, self.base, training=train)
            new = loop.trial.distribution(self.head, self.x, self.base, training=train)
            torch.testing.assert_close(old.joint(), new.joint(), atol=1e-12, rtol=0)
            torch.testing.assert_close(old.entropy(), new.entropy(), atol=1e-12, rtol=0)
            self.assertTrue(torch.equal(old.mode(), new.mode()))
            self.assertFalse(new.joint()[:, 0, 1].any())
            shifted = shift_gate(new, torch.full((4,), 100.))
            self.assertTrue(torch.equal(old.joint()[1::2], shifted.joint()[1::2]))
            self.assertTrue(torch.equal(old.walk, shifted.walk))
            self.assertTrue(torch.equal(old.roll, shifted.roll))

    def test_joint_kl_counts_both_terms_and_rejects_drift(self):
        with torch.no_grad():
            self.head.gate[-1] = .2
            self.head.weight[0] = .4
        new = self.head.distribution(self.x, self.base)
        parts = kl_parts(self.base, new)
        self.assertGreater(parts["gate"], 0)
        self.assertGreater(parts["direction"], 0)
        self.assertAlmostEqual(parts["flat"], parts["gate"]+parts["direction"], places=12)
        with self.assertRaisesRegex(ValueError, "walk"):
            kl_parts(self.base, SplitActions(new.branch, new.walk.roll(1, 1), new.roll))
        with self.assertRaises(ValueError):
            shift_gate(new, torch.full((4,), float("nan")))

    def batch(self, lock, button, adv):
        x = self.x[:1]
        base = self.actor.base(x, [lock], False)
        trial = DirectionTrial("original")
        dist = self.head.distribution(x, base)
        a = torch.tensor([[lock or 2, button]])
        sample = DirectionSample(trial.prior, a, dist.log_prob(a).detach(), x, base)
        self.head.zero_grad(set_to_none=True)
        loss, _ = trial.loss(self.head, sample, torch.tensor([adv]), clip=.1)
        loss.backward()
        return sample

    def test_gate_and_direction_gradients(self):
        for adv in (1., -1.):
            for button in (0, 1):
                self.batch(0, button, adv)
                self.assertGreater(float(self.head.gate.grad[-1])*adv*(1-2*button), 0)
                self.assertEqual(bool(self.head.weight.grad.abs().sum()), bool(button))
        self.batch(2, 0, 1.)
        self.assertFalse(self.head.gate.grad.any())
        self.assertFalse(self.head.weight.grad.any())

    def test_locked_and_walk_only_batches_skip_momentum(self):
        learner = self.actor.learner
        for lock, roll, gate_steps, dir_steps in ((0, 1, 1, 1), (0, 0, 2, 1), (3, 0, 2, 1)):
            sample = self.batch(lock, roll, 1.)
            learner.mask_gradients(sample)
            learner.opt.step()
            self.assertEqual(learner.opt.state[self.head.gate]["step"], gate_steps)
            self.assertEqual(learner.opt.state[self.head.weight]["step"], dir_steps)

    def test_ppo_gate_alone_flips_deterministic_action(self):
        # A controlled near-tie. Identical direction rows make direction gradients zero.
        x = torch.zeros(1, 9, 71)
        walk = torch.tensor([[.5]+[.5/8]*8], dtype=torch.double).log()
        roll = torch.tensor([[.5]+[.5/7]*7], dtype=torch.double).log()
        base = SplitActions(torch.tensor([[1e-5, 0.]], dtype=torch.double).log_softmax(1), walk, roll)
        trial = DirectionTrial()
        a = torch.tensor([[1, 1]])
        dist = trial.distribution(self.head, x, base, training=False)
        self.assertEqual(dist.mode().tolist(), [[0, 0]])
        sample = DirectionSample(trial.prior, a, dist.log_prob(a).detach(), x, base)
        loss, _ = trial.loss(self.head, sample, torch.ones(1), clip=.1)
        loss.backward()
        self.actor.learner.opt.step()
        after = trial.distribution(self.head, x, base, training=False)
        self.assertTrue(torch.equal(after.roll, dist.roll))
        self.assertEqual(after.mode().tolist(), [[1, 1]])

    def test_recovery_and_version_isolation(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)/"a"
            result = self.actor.run(folder, "train", 16401, client=SyntheticClient())
            self.assertGreater(result["update"]["gate_change"], 0.)
            for other in (DirectionLoop("distance", horizon=2.8), GateLoop("original", horizon=2.8)):
                with self.assertRaisesRegex(ValueError, "experiment"):
                    other.restore(folder, expected=result["checkpoint"])
            resumed = GateLoop("distance", horizon=2.8)
            resumed.restore(folder, expected=result["checkpoint"])
            self.assertTrue(state_equal(self.actor.learner.state(), resumed.learner.state()))

    def test_reject_excessive_or_nan_kl_atomically(self):
        with tempfile.TemporaryDirectory() as temp:
            before = deepcopy(self.actor.learner.state())
            for i, invalid in enumerate((.004, float("nan"))):
                folder = Path(temp)/str(i)
                with patch.object(type(self.actor.learner), "policy_kl", return_value=invalid):
                    with self.assertRaisesRegex(ValueError, "Whole-episode KL"):
                        self.actor.run(folder, "train", 16401, client=SyntheticClient())
                self.assertTrue((folder/"failure.json").exists())
                self.assertFalse((folder/"accepted.json").exists())
                self.assertTrue(state_equal(before, self.actor.learner.state()))
