import unittest

import numpy as np
import torch
from torch.nn import functional as F

from scripts.adr127_conditional_bc import (ConditionalMove, bc, choose, joint_log_probs,
                                           response, transitions)


class ConditionalBC(unittest.TestCase):
    def test_gate_can_move_even_when_stop_is_largest_joint_action(self):
        gate = torch.tensor([[0., .1], [2., 2.], [1., 2.]])
        direction = torch.zeros(3, 8)
        direction[2, 7] = 10.
        self.assertEqual(choose(gate, direction).tolist(), [1, 0, 8])
        self.assertEqual(joint_log_probs(gate, direction).argmax(1).tolist(), [0, 0, 8])

    def test_joint_probability_and_masked_gradient(self):
        gate = torch.randn(4, 2, requires_grad=True)
        direction = torch.randn(4, 8, requires_grad=True)
        target = torch.tensor([0, 8, 0, 3])
        prev = torch.tensor([1, 8, 0, 2])
        keep = torch.tensor([True, True, False, False])
        joint = joint_log_probs(gate, direction)
        torch.testing.assert_close(joint.exp().sum(1), torch.ones(4))
        loss = bc.bc_loss(joint[torch.arange(4), target], prev, target, keep)
        expected = (3*F.cross_entropy(gate[:1], torch.tensor([0])) +
                    F.cross_entropy(gate[1:2], torch.tensor([1])) +
                    F.cross_entropy(direction[1:2], torch.tensor([7])))/4
        torch.testing.assert_close(loss, expected)
        loss.backward()
        self.assertEqual(direction.grad[[0, 2, 3]].abs().sum().item(), 0.)
        self.assertGreater(direction.grad[1].abs().sum().item(), 0.)
        self.assertTrue((gate.grad[:2].abs().sum(1) > 0).all())
        self.assertEqual(gate.grad[2:].abs().sum().item(), 0.)

    def test_direction_permutation_and_input_width(self):
        model = ConditionalMove()
        x = torch.randn(3, 9, 16)
        p = torch.tensor([1, 2, 7, 0, 4, 3, 6, 5])
        gate, directions = model(x)
        other, permuted = model(torch.cat((x[:, :1], x[:, 1:][:, p]), 1))
        torch.testing.assert_close(gate, other)
        torch.testing.assert_close(directions[:, p], permuted)
        with self.assertRaises(ValueError):
            model(torch.zeros(1, 9, 17))

    def test_stop_only_batch_trains_gate_and_encoder(self):
        model = ConditionalMove()
        lp = joint_log_probs(*model(torch.randn(8, 9, 16)))
        (-lp[:, 0].mean()).backward()
        self.assertEqual(model.direction.weight.grad.abs().sum().item(), 0.)
        self.assertGreater(model.gate[-1].weight.grad.abs().sum().item(), 0.)
        self.assertGreater(model.encoder[0].weight.grad.abs().sum().item(), 0.)

    def test_first_response_and_single_transition_per_stop(self):
        events = [dict(label="observe" if i % 2 == 0 else "exposed_stop", risk=i % 2 == 1,
                       prior=i) for i in range(4)]
        self.assertEqual(list(transitions(events)), [1])
        valid = np.zeros((3, 9), dtype=bool)
        valid[:, 2] = True
        self.assertEqual(response([0, 1, 2], valid), dict(offset=1, action=1, feasible=False))
        self.assertTrue(response([0, 0, 2], valid)["feasible"])
        self.assertIsNone(response([0, 0, 0], valid)["offset"])
