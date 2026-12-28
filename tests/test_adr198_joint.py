import unittest

import numpy as np
import torch

from scripts import adr198_joint as m


class JointTests(unittest.TestCase):
    def test_one_input_at_a_time(self):
        x = torch.arange(2*17*91).reshape(2, 17, 91)
        original = x.clone()
        for name, k in (("sweep", 5), ("late_body", 6)):
            y = m.change_input(x, name)
            self.assertTrue((y[:, :, k] == x[:, :1, k]).all())
            y[:, :, k] = x[:, :, k]
            self.assertTrue(torch.equal(x, y))
        off = m.change_input(x, "gun")
        self.assertTrue(torch.equal(x[:, :, :46], off[:, :, :46]))
        self.assertFalse(off[:, :, 46:].any())
        self.assertTrue(torch.equal(original, x))

    def test_mask_and_direction(self):
        logits = torch.zeros(2, 17)
        logits[:, 3] = 1
        logits[:, 15] = 2
        best, dirs = m.choices(logits, torch.tensor([True, False]))
        self.assertEqual(best, [3, 15])
        self.assertEqual(dirs, [15, 15])

    def test_moving_enemy_and_wall(self):
        raw = dict(player=dict(x=110., y=10.),
                   room=dict(base_x=100, base_y=0, enemies=[dict(x=115., y=10., vx=1., vy=0.)]))
        path, gap = m.endpoints(raw)
        np.testing.assert_allclose(path[0], [110., 15.39169])
        np.testing.assert_allclose(path[2], [115.39169, 10.])
        self.assertAlmostEqual(gap[2], 5.722-5.39169)
        raw["player"]["x"] = 118.
        self.assertAlmostEqual(m.endpoints(raw)[0][2, 0], 118.563)

    def test_strict_near_boundary_and_separate_alternatives(self):
        def row(pred, actual):
            return dict(action=9, original=9, gun=0, sweep=9, late_body=10,
                        gun_roll=9, sweep_roll=9, late_body_roll=10,
                        clean=False, hit=True, contact=False, after_land=True, near_gun=False,
                        land_gun=False, predicted_center=pred, actual_center=actual, chosen_ok=False,
                        alt_rolls=[], alt_nonroll=[1], swept_contact=False, crossed=True)
        result = m.roll_stats([row(2., 1.9), row(1.9, 2.)])
        self.assertEqual((result["missed"], result["false_alarm"]), (1, 1))
        self.assertEqual((result["alt_rolls"], result["alt_nonroll"]), (0, 2))
        self.assertEqual(result["changed"]["gun"], 2)
        self.assertEqual(result["direction_changed"]["gun"], 0)
