import unittest

import numpy as np
import torch

from scripts.adr130_temporal_bc import (WIDTH, episode_features, expanded, histogram,
                                        prior, reverse_older, sensitivity)


def frame(t, shot=False):
    return dict(t=t, projectiles=[dict(x=1., y=2., vx=8., vy=0.)] if shot else [])


class TemporalBC(unittest.TestCase):
    def test_age_scaling_rebins_only_seen_events(self):
        rows = [frame(0), frame(.1, True), frame(.3), frame(2.5), frame(3.1), frame(4.1)]
        normal, short, long = (histogram(rows, factor) for factor in (4, 3, 5))
        self.assertEqual(normal[2, 1].item(), 1)
        self.assertEqual(short[2, 0].item(), 1)
        self.assertEqual(long[3].sum().item(), 0)
        self.assertEqual(normal[4].sum().item(), 0)
        self.assertEqual(short[4, 11].item(), 1)
        self.assertFalse(short[5].any())
        self.assertFalse(histogram(rows, None).any())
        with self.assertRaises(ValueError):
            histogram(rows, 0)

    def test_episode_reset_prefix_and_lag_order(self):
        rows = [frame(i/10, i in (1, 7)) for i in range(8)]
        x = torch.arange(8.).view(-1, 1, 1).expand(-1, 9, 16)
        full = episode_features(x, rows)
        self.assertTrue(torch.equal(full[:7], episode_features(x[:7], rows[:7])))
        self.assertTrue(torch.equal(full[..., :16], x))
        self.assertEqual(full[6, 0, :64:16].tolist(), [6., 1., 3., 6.])
        tail = episode_features(x[1:], rows[1:])
        self.assertFalse(tail[0, :, 16:].any())
        self.assertEqual(tail[1, 0, :64:16].tolist(), [2., 1., 1., 1.])
        self.assertTrue(torch.equal(full[:, 0, -15:], full[:, -1, -15:]))
        with self.assertRaises(ValueError):
            episode_features(x, rows[1:])

    def test_widening_preserves_initial_predictions(self):
        base = prior.ConditionalMove()
        wide = expanded(base)
        x = torch.randn(4, 9, WIDTH)
        for a, b in zip(base(x[..., :16]), wide(x), strict=True):
            torch.testing.assert_close(a, b)
        self.assertFalse(wide.encoder[0].weight[:, 16:].any())
        self.assertEqual(base.encoder[0].weight.shape, (48, 16))
        with self.assertRaises(ValueError):
            wide(x[..., :16])

    def test_masking_only_histogram_keeps_differences_trainable(self):
        model = expanded(prior.ConditionalMove())
        x = torch.randn(3, 9, WIDTH)
        x[..., -15:] = 0
        gate, direction = model(x)
        (gate.sum()+direction.sum()).backward()
        grad = model.encoder[0].weight.grad
        self.assertFalse(grad[:, -15:].any())
        self.assertTrue(grad[:, 16:-15].any())
        with torch.no_grad():
            model.encoder[0].weight[:, 16:-15].copy_(grad[:, 16:-15])
            original = model(x)
            x[..., -15:] = 3.
            for a, b in zip(original, model(x), strict=True):
                self.assertTrue(torch.equal(a, b))

    def test_fixed_count_control_preserves_recent_bins_and_current_state(self):
        x = torch.arange(WIDTH).reshape(1, 1, WIDTH).expand(2, 9, -1)
        altered = reverse_older(x)
        self.assertTrue(torch.equal(altered[..., :-13], x[..., :-13]))
        self.assertTrue(torch.equal(altered[..., -1], x[..., -13]))
        self.assertTrue(torch.equal(altered.sum(-1), x.sum(-1)))
        self.assertTrue(torch.equal(reverse_older(altered), x))

    def test_heading_changes_are_not_gate_changes(self):
        ref = np.array([0, 1, 5, 0]), np.array([.4, .8, .8, .2])
        metrics = sensitivity(np.array([3, 2, 0, 0]), np.array([.6, .8, .4, .2]),
                              ref, np.array([True, True, False, False]))
        self.assertEqual(metrics["action_changes"], 3)
        self.assertEqual(metrics["gate_changes"], 2)
        self.assertEqual(metrics["risk_gate_changes"], 1)
        self.assertEqual(metrics["mean_abs_move"], .15)
