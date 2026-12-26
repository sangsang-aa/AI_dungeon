import unittest

import numpy as np

from scripts.adr135_timing import GRID, forecast, swept


def scene():
    return dict(room=dict(base_x=100., base_y=50., enemies=[
        dict(x=115., y=60., vx=0., vy=0.)]), player=dict(x=110., y=60.),
        projectiles=dict(items=[]))


class RollTimingTests(unittest.TestCase):
    def setUp(self):
        self.profile = dict(time=.7, protected=.35, distance=5.4*GRID, low=[1.4, 2.1], high=[18.5, 19.4])

    def test_swept_contact_between_samples(self):
        r = scene()
        d = swept(np.array([[[10., 10.], [16., 10.]]]), np.array([0., 1.]), r,
                  [dict(x=115., y=60., vx=-4., vy=0.)])
        self.assertAlmostEqual(d.item(), 0.)

    def test_forecast_direction_wall_and_no_leakage(self):
        r = scene()
        curves, enemy, predicted, crossing = forecast(r, self.profile)
        self.assertFalse(predicted or crossing.any())
        self.assertAlmostEqual(enemy[3], 0.)
        self.assertAlmostEqual(enemy[7], 5.)
        self.assertAlmostEqual(curves[3, -1, 0], 15.4)
        r["player"]["y"] = 53.
        self.assertAlmostEqual(forecast(r, self.profile)[0][5, -1, 1], 2.1)

    def test_requires_original_threat_not_just_rolling_into_bullet(self):
        r = scene()
        r["projectiles"]["items"] = [dict(x=113., y=60., vx=-8., vy=0., radius=.18)]
        _, _, predicted, crossing = forecast(r, self.profile)
        self.assertTrue(predicted and crossing[3])
        self.assertFalse(crossing[0] or crossing[7])
        r["projectiles"]["items"][0]["vx"] = 0.
        _, _, predicted, crossing = forecast(r, self.profile)
        self.assertFalse(predicted or crossing.any())
