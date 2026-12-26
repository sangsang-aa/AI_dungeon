import unittest

import numpy as np

from scripts import adr151_observation as audit
from scripts.adr151_physics import speed_bucket
from scripts.adr151_walls import compare
from etg_gym.mpc import paths
from etg_gym.roll_guide import threat_bullets


def frame(x=10., y=10.):
    return dict(player=dict(x=x, y=y, invuln=False, hp=3.),
                room=dict(fixed=True, dims_x=20, dims_y=20, base_x=0., base_y=0.,
                          enemies=[dict(x=15., y=16., vx=0., vy=0., radius=.375)]),
                projectiles=dict(items=[dict(x=10., y=13., vx=0., vy=-8., radius=.188)]))


class ObservationTests(unittest.TestCase):
    def test_trajectory_groups(self):
        self.assertEqual([speed_bucket(v) for v in (5.1, 7.98, 6., 0.)], ["5", "8", "other", "other"])

    def test_layout_and_padding(self):
        h = []
        x = audit.rebuild(frame(), 0, 0., 1., h)
        self.assertEqual(x.shape, (9, 71))
        self.assertEqual(x.dtype, np.float32)
        self.assertTrue((x[:, 16:64] == 0).all())
        self.assertTrue((x[0, 65:] == 0).all())
        self.assertTrue((x[:, 64] == 1.).all())
        self.assertTrue((x[:, 15] == 1.).all())
        y = audit.rebuild(frame(), 2, .1, .75, h)
        for offset in (16, 32, 48):
            np.testing.assert_array_equal(y[:, offset:offset+16], y[:, :16]-x[:, :16])
        self.assertEqual(y[2, 5], 1.)
        self.assertAlmostEqual(y[0, 12], .2)
        self.assertTrue((y[:, 15] == 0.).all())
        self.assertTrue((y[:, 64] == .75).all())

    def test_history_is_causal_and_resets(self):
        h = []
        xs = [audit.rebuild(frame(), i, .1, .5, h) for i in range(8)]
        for lag, offset in ((1, 16), (3, 32), (6, 48)):
            np.testing.assert_array_equal(xs[7][:, offset:offset+16], xs[7][:, :16]-xs[7-lag][:, :16])
        self.assertTrue((audit.rebuild(frame(), 0, 0., 1., [])[:, 16:64] == 0.).all())

    def test_speed_only_affects_predictive_columns(self):
        r = frame()
        corrected = audit.scale_raw(r, audit.SCALE)
        self.assertEqual(threat_bullets(r), [0])
        self.assertFalse(threat_bullets(corrected))
        x, y = [audit.rebuild(s, 0, 0., 1., []) for s in (r, corrected)]
        change = audit.changed_columns(x[None], y[None])
        altered = set(np.flatnonzero(change["per_column"]))
        self.assertTrue(altered)
        self.assertTrue(altered <= {0, 1, 2, 3, 4, 68, 69})
        self.assertEqual(r["projectiles"]["items"][0]["vy"], -8.)

    def test_wall_discrepancy_is_reproducible(self):
        pos, curve = paths(frame(y=19.375))
        self.assertAlmostEqual(float(pos[1]-curve[0, 0, 0, 1]), .725, places=5)
        self.assertEqual(audit.HIGH[1], 19.375)

    def test_straight_walk_control(self):
        pos = np.array([10., 19.375])
        different, nominal, trial = compare(pos, 1, pos)
        self.assertTrue(different)
        self.assertAlmostEqual(nominal, .725)
        self.assertEqual(trial, 0.)
        self.assertFalse(compare(np.array([10., 10.]), 3, np.array([11., 10.]))[0])

    def test_metadata_is_not_input(self):
        a, b = frame(), frame()
        b.update(seq=999, frame=120, events=dict(death_count=91))
        b["room"]["enemies"][0].update(guid="abc", hp=0)
        b["player"].update(coins=999, gun_id=999)
        np.testing.assert_array_equal(audit.rebuild(a, 0, 0., .4, []), audit.rebuild(b, 0, 0., .4, []))
