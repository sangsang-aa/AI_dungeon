import unittest

import torch

from scripts.adr108_scores import attribute, paired_gap, sensitivities


class ScoreAttribution(unittest.TestCase):
    def test_interaction_is_split_and_common_context_is_held(self):
        def score(x):
            a, b, c = x.split(1, -1)
            return 2*a - b + 4*a*b + a*c

        move = torch.tensor([[0., 0., 3.], [1., 1., 0.]])
        stop = torch.tensor([[1., 1., 3.], [0., 0., 0.]])
        parts = attribute(score, move, stop, dict(a=[0], b=[1]))
        self.assertEqual(parts["a"].tolist(), [7., -4.])
        self.assertEqual(parts["b"].tolist(), [1., -1.])
        with self.assertRaises(AssertionError):
            attribute(score, move, stop, dict(a=[0]))

    def test_original_move_is_fixed_for_additive_gap_only(self):
        raw = torch.tensor([[1., 2., 0.], [2., 1., 0.]])
        final = torch.tensor([[1., 0., 3.], [2., 0., 1.]])
        best = 1 + final[:, 1:].argmax(1)
        self.assertEqual(paired_gap(raw, best).tolist(), [1., 2.])
        self.assertEqual((raw[:, 0] - raw[:, 1:].amax(1)).tolist(), [-1., 1.])
        torch.testing.assert_close(paired_gap(raw, best) + paired_gap(final-raw, best),
                                   paired_gap(final, best))

    def test_local_slopes_on_selected_rows(self):
        class Quadratic:
            @staticmethod
            def score(rows):
                return rows[..., 2:3] ** 2

        x = torch.zeros(2, 3, 4)
        x[..., 2] = torch.tensor([[1., 2., 3.], [4., 5., 6.]])
        with torch.no_grad():
            slopes = sensitivities(Quadratic(), x, torch.tensor([2, 1]))
        self.assertEqual(slopes.tolist(), [[2., 6.], [8., 10.]])
        self.assertFalse(x.requires_grad)
