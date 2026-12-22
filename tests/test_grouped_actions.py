import unittest

import torch

from scripts.adr122_grouped_actions import decode


class GroupedActions(unittest.TestCase):
    def test_split_mass_selects_best_direction(self):
        logits = torch.tensor([[2., 1., 1.5, 1., 1., 1., 1., 1., 1.]])
        action, error = decode(logits)
        self.assertEqual(logits.argmax(1).item(), 0)
        self.assertEqual(action.item(), 2)
        self.assertLess(error, 1e-12)

    def test_equal_mass_stops_and_direction_ties_use_first(self):
        x = torch.full((2, 9), -1000.)
        x[0, [0, 8]] = 0.
        x[1, [3, 8]] = 0.
        self.assertEqual(decode(x)[0].tolist(), [0, 3])

    def test_very_confident_stop_and_move(self):
        x = torch.zeros(2, 9)
        x[0, 0] = x[1, 8] = 1000.
        action, error = decode(x)
        self.assertEqual(action.tolist(), [0, 8])
        self.assertEqual(error, 0.)

    def test_reject_wrong_shape_and_nan(self):
        for x in (torch.zeros(1, 8), torch.full((1, 9), float("nan"))):
            with self.assertRaises(AssertionError):
                decode(x)
