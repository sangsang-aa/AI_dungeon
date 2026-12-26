import unittest

import numpy as np

from etg_gym.mpc import DT, SPEED, WALL_BAND, features, paths, stop_guard
from etg_gym.roll_env import Wire, make_roll_env
from etg_gym.roll_metrics import describe
from etg_gym.roll_prediction import LOW, HIGH
from scripts.adr152_probe import rp, verify_wire


def room(x=10., y=10.):
    return dict(room=dict(fixed=True, dims_x=20, dims_y=20, base_x=263, base_y=6, enemies=[]),
                player=dict(x=263+x, y=6+y, invuln=False, hp=3), projectiles=dict(items=[]))


class WalkBoundsTests(unittest.TestCase):
    def test_legacy_is_the_default(self):
        raw = room(y=HIGH[1])
        self.assertAlmostEqual(paths(raw)[1][0, 0, 0, 1], 18.65, places=5)
        np.testing.assert_array_equal(features(raw, 0, 0), features(raw, 0, 0, walk_bounds=0))
        self.assertEqual(make_roll_env(Wire([])).walk_bounds, 0)

    def test_stationary_and_corners(self):
        for x in (LOW[0], 10., HIGH[0]):
            for y in (LOW[1], 10., HIGH[1]):
                pos, curve = paths(room(x, y), walk_bounds=1)
                self.assertEqual(curve.dtype, np.float32)
                self.assertTrue((curve[:, :, 0] == pos).all())
                self.assertTrue((curve[0, 0] == pos).all())
                self.assertTrue((curve >= LOW-1e-6).all() and (curve <= HIGH+1e-6).all())

    def test_orthogonal_and_reverse_after_collision(self):
        pos, c = paths(room(10., HIGH[1]), walk_bounds=1)
        np.testing.assert_allclose(c[1, 5, 2], pos)
        np.testing.assert_allclose(c[1, 5, -1], pos-[0., 4*DT*SPEED], atol=2e-6)
        np.testing.assert_allclose(c[3, 3, -1], pos+[6*DT*SPEED, 0.], atol=2e-6)
        self.assertGreater(c[2, 2, -1, 0], pos[0])
        self.assertEqual(c[2, 2, -1, 1], pos[1])

    def test_equal_penalty_on_equal_margins(self):
        for gap in (0., .1, .5, WALL_BAND, 1.):
            for xy in ((10, LOW[1]+gap), (10, HIGH[1]-gap), (LOW[0]+gap, 10), (HIGH[0]-gap, 10)):
                x = features(room(*xy), 0, 0, walk_bounds=1)
                cost = max(0., .85-gap)
                self.assertAlmostEqual(x[0, 9], cost, places=5)
                self.assertAlmostEqual(x[0, 1], cost*.35, places=5)

    def test_interior_legacy_equality(self):
        r = room()
        r["projectiles"]["items"] = [dict(x=274., y=16., vx=-8., vy=0., radius=.2)]
        np.testing.assert_array_equal(features(r, 1, .5), features(r, 1, .5, walk_bounds=1))

    def test_invalid_version_and_wrong_room(self):
        for invalid in (-1, 2, 1., True, None, "1"):
            with self.assertRaises(ValueError):
                make_roll_env(Wire([]), walk_bounds=invalid)
            with self.assertRaises(ValueError):
                paths(room(), walk_bounds=invalid)
        r = room()
        r["room"]["fixed"] = False
        with self.assertRaises(ValueError):
            paths(r, walk_bounds=1)

    def test_stationary_threat_uses_measured_center(self):
        r = room(10., HIGH[1])
        r["projectiles"]["items"] = [dict(x=274.4, y=6+HIGH[1], vx=-8., vy=0., radius=.15)]
        self.assertFalse(stop_guard(r))
        self.assertTrue(stop_guard(r, walk_bounds=1))
        self.assertGreater(features(r, 0, 0, walk_bounds=1)[0, 2], features(r, 0, 0)[0, 2])

    def test_reset_clears_every_history_column(self):
        src = rp.ROOT/"artifacts/adr153_velocity/check_20261226_0906/run/kin/0/wire.jsonl"
        if not src.exists():
            self.skipTest("Local ADR-153 recording required")
        env = make_roll_env(Wire([]), roster=0, horizon=15., bullet_geometry=True,
                            shot_velocity=1, walk_bounds=1)
        try:
            for _ in range(2):
                tape = rp.read_rows(src)
                env.base.client = verify_wire(tape, True)
                x, info = env.reset()
                self.assertEqual(info["walk_bounds"], 1)
                self.assertEqual(x.shape, (9, 71))
                self.assertFalse(x[:, 16:64].any())
                first = next(e["request"] for e in tape if e["kind"] == "send" and not e["request"]["reset"])
                y = env.step([first["move"], first["roll"]])[0]
                for start in (16, 32, 48):
                    np.testing.assert_array_equal(y[:, start:start+16], y[:, :16]-x[:, :16])
                env.history[-1].fill(1)
        finally:
            env.close()

    def test_stop_diagnostics_follow_observation_version(self):
        r = room(10., HIGH[1])
        r["projectiles"]["items"] = [dict(x=274.4, y=6+HIGH[1], vx=-8., vy=0., radius=.15)]
        rows = [dict(raw=r, obs=features(r, 0, 0), info={}),
                dict(info=dict(damage_taken=0.), action=0, reward=0.)]
        self.assertFalse(describe(rows)[1]["near"][0])
        rows[0]["info"]["walk_bounds"] = 1
        with self.assertRaisesRegex(ValueError, "Inconsistent walk_bounds"):
            describe(rows)
        rows[1]["info"]["walk_bounds"] = 1
        rows[0]["obs"] = features(r, 0, 0, walk_bounds=1)
        self.assertTrue(describe(rows)[1]["near"][0])
