import unittest
import numpy as np

from etg_gym.action_proximity import predict_proximity
from etg_gym.proximity import proximity
from etg_gym.roll_prediction import TIMES


def scene(*positions, y=10.):
    enemies = [dict(x=x, y=y0, vx=0., vy=v) for x,y0,v in positions]
    return dict(player=dict(x=10., y=y), room=dict(enemies=enemies,
                base_x=0., base_y=0., dims_x=20, dims_y=20, fixed=True))


class ActionTest(unittest.TestCase):
    def test_short_walk(self):
        r = predict_proximity(scene((10., 13., 0.)), horizon=TIMES[4])
        self.assertAlmostEqual(r.nearest[1,2], 3.-7*TIMES[4])
        with self.assertRaises(ValueError):
            predict_proximity(scene(), horizon=.75)

    def test_cross_and_switch(self):
        raw = scene((10., 8., 0.), (10., 12.34, 0.), (10., 15.4, 0.))
        r = predict_proximity(raw)
        self.assertEqual(r.distances.shape, (17,3,3))
        self.assertAlmostEqual(r.nearest[9,1], 0., places=9)
        self.assertEqual(r.distances[9].argmin(axis=0).tolist(), [0,1,2])
        self.assertAlmostEqual(r.risk[9,0], proximity(raw).intensity)
        raw["room"]["enemies"].reverse()
        raw["damage_probe"] = {"events": ["irrelevant"]}
        np.testing.assert_array_equal(predict_proximity(raw).risk, r.risk)

    def test_closing_and_escape(self):
        r = predict_proximity(scene((10., 13., -2.)))
        self.assertAlmostEqual(r.nearest[0,2], 3.-2*.722)
        self.assertLess(r.vs_stop[5,2], 0.)
        self.assertGreater(r.risk[1,1], .99)
        self.assertAlmostEqual(r.nearest[5,2], 3.+5*.722)
        self.assertAlmostEqual(r.nearest[13,2], 3.+5.39169-2*.722)

    def test_wall_and_missing(self):
        raw = scene((10., 18., 0.), y=19.)
        self.assertAlmostEqual(predict_proximity(raw).nearest[9,2], 1.375)
        self.assertFalse(predict_proximity(scene()).risk.any())
        raw["room"]["all"] = 3
        with self.assertRaises(ValueError):
            predict_proximity(raw)
        with self.assertRaises(ValueError):
            predict_proximity(scene((1., 1., float("nan"))))
