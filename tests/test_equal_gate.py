import unittest

import numpy as np
import torch
from torch.nn import functional as F

from scripts.adr128_equal_gate import branch_weights, equal_loss, ordering, prior


class EqualGate(unittest.TestCase):
    def setUp(self):
        # wait, start, continue, turn, stop, excluded wait, excluded move
        self.prev = torch.tensor([0, 0, 4, 4, 5, 0, 0])
        self.target = torch.tensor([0, 8, 4, 1, 0, 0, 3])
        self.keep = torch.tensor([True]*5 + [False]*2)

    def test_transition_and_mask_weights(self):
        gate, direction = branch_weights(self.prev, self.target, self.keep)
        self.assertEqual(gate.tolist(), [1, 1, 1, 1, 1, 0, 0])
        self.assertEqual(direction.tolist(), [0, 3, 1, 3, 0, 0, 0])

    def test_ranking_counts_ties_as_half(self):
        self.assertEqual(ordering(np.array([.2, .7]), np.array([.2, .5])), .625)

    def test_only_gate_gradient_changes_at_fixed_logits(self):
        gate = torch.randn(7, 2, dtype=torch.float64, requires_grad=True)
        direction = torch.randn(7, 8, dtype=torch.float64, requires_grad=True)
        lp = prior.joint_log_probs(gate, direction)[torch.arange(7), self.target]
        old = prior.bc.bc_loss(lp, self.prev, self.target, self.keep)
        new = equal_loss(gate, direction, self.prev, self.target, self.keep)
        a, b = torch.autograd.grad(old, (gate, direction))
        c, d = torch.autograd.grad(new, (gate, direction))
        torch.testing.assert_close(a, c*(1+2*(self.prev != self.target))[:, None])
        torch.testing.assert_close(b, d)
        self.assertEqual(c[~self.keep].abs().sum().item(), 0.)
        self.assertEqual(d[(self.target == 0) | ~self.keep].abs().sum().item(), 0.)
        self.assertTrue((d[[1, 2, 3]].abs().sum(1) > 0).all())

    def test_all_stops_have_finite_loss_and_original_denominator(self):
        gate = torch.tensor([[2., 0.], [0., 3.]])
        direction = torch.zeros(2, 8, requires_grad=True)
        loss = equal_loss(gate, direction, torch.tensor([1, 0]), torch.tensor([0, 0]),
                          torch.tensor([True, False]))
        torch.testing.assert_close(loss, F.cross_entropy(gate[:1], torch.tensor([0]))/2)
        loss.backward()
        self.assertEqual(direction.grad.abs().sum().item(), 0.)
