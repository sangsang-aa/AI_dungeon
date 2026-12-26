import copy
import unittest

import numpy as np

from etg_gym.roll_env import Wire, make_roll_env
from etg_gym.roll_guide import (LATE_START, SWEEP_TIMES, _swept_fractions,
                                bullet_roll_features, full_roll_features)
from etg_gym.roll_prediction import DURATION, HIGH
from scripts.adr152_probe import rp, verify_wire
from scripts.adr155_tail import predict
from tests.test_adr155_tail import frame


def shot(y, vy=0., x=10., vx=0.):
    return dict(x=x, y=y, vx=vx, vy=vy, radius=.1)


class WindowTests(unittest.TestCase):
    def test_empty_and_stop(self):
        features, transition = full_roll_features(frame())
        self.assertEqual(features.shape, (9, 3))
        self.assertEqual(transition.shape, (8,))
        self.assertEqual(features.dtype, np.float32)
        self.assertFalse(features[:, :2].any() or transition.any() or features[0].any())

    def test_late_only_and_after_landing(self):
        r = frame([shot(15.6)])
        self.assertFalse(bullet_roll_features(r)[1, 1])
        x, early = full_roll_features(r)
        self.assertFalse(early[0])
        self.assertAlmostEqual(x[1, 1], (SWEEP_TIMES[-1]-SWEEP_TIMES[-2])/(DURATION-LATE_START))
        self.assertFalse(full_roll_features(frame([shot(19.4, -4.)]))[0][1, 1])

    def test_early_only_is_diagnostic(self):
        r = frame([shot(12.8)])
        x, early = full_roll_features(r)
        self.assertGreater(early[0], 0)
        self.assertEqual(x[1, 1], 0)
        self.assertTrue(bullet_roll_features(r)[1, 1])

    def test_tangent_at_split_and_fast_crossing(self):
        rel = np.zeros((1, 1, len(SWEEP_TIMES), 2))
        rel[0, 0, :, 0] = SWEEP_TIMES - LATE_START
        rel[0, 0, :, 1] = .5
        early, late = _swept_fractions(rel, np.array([.5]))
        self.assertTrue(early[0] > 0 and late[0] > 0)
        rel[0, 0, :, 0] = 1000*(SWEEP_TIMES-.51)
        rel[0, 0, :, 1] = 0
        self.assertGreater(abs(rel[0, 0, :, 0]).min(), .1)
        early, late = _swept_fractions(rel, np.array([.1]))
        self.assertEqual(early[0], 0)
        self.assertGreater(late[0], 0)

    def test_overlapping_bullets_and_full_coverage(self):
        r = frame([shot(15.5)])
        one = full_roll_features(r)
        r["projectiles"]["items"] *= 3
        for a, b in zip(one, full_roll_features(r)):
            np.testing.assert_array_equal(a, b)
        r["player"]["y"] = HIGH[1]
        r["projectiles"]["items"] = [shot(HIGH[1])]
        x, early = full_roll_features(r)
        self.assertEqual((x[1, 1], early[0]), (1., 1.))

    def test_wall_corner_and_outward_diagonal(self):
        r = frame()
        r["player"].update(x=HIGH[0], y=HIGH[1])
        x, _ = full_roll_features(r)
        np.testing.assert_array_equal(x[1:4, 2], np.ones(3))
        self.assertAlmostEqual(x[5, 2], 0.)
        r["player"].update(x=10., y=HIGH[1]-5.)
        self.assertAlmostEqual(full_roll_features(r)[0][1, 2], 1.-5./5.39169)
        self.assertAlmostEqual(bullet_roll_features(r)[1, 2], 0.)

    def test_causal_and_legacy_threat_column(self):
        r = frame([shot(11., -8.), shot(14., -4.), shot(12., x=11., vx=-5.)])
        before = copy.deepcopy(r)
        x, early = full_roll_features(r)
        self.assertEqual(r, before)
        self.assertTrue(x[:, 0].any())
        np.testing.assert_array_equal(x[:, 0], bullet_roll_features(r)[:, 0])
        r["events"] = {"roll": {"matched": True, "contact": True}}
        r["shot_probe"] = {"crossed": [15]}
        for a, b in zip((x, early), full_roll_features(r)):
            np.testing.assert_array_equal(a, b)

    def test_differential_against_audit(self):
        rng = np.random.default_rng(156)
        for _ in range(50):
            r = frame([shot(*s) for s in rng.uniform([1,-8,1,-8], [19,8,19,8], (24,4))])
            r["player"].update(x=rng.uniform(1.44,18.56), y=rng.uniform(2.13,19.37))
            x, early = full_roll_features(r)
            ref = predict(r)
            np.testing.assert_array_equal(x[1:, 1]>0, [p["flags"]["late"] for p in ref])
            np.testing.assert_array_equal(early>0, [p["flags"]["early"] for p in ref])
            np.testing.assert_allclose(x[1:, 2], [p["loss"] for p in ref], atol=1e-6)
            np.testing.assert_array_equal(x[:, 0], bullet_roll_features(r)[:, 0])
            self.assertTrue(np.all((x>=0) & (x<=1)))

    def test_reject_bad_config_and_data(self):
        for version in (-1, 2, 1., True, None, "1"):
            with self.assertRaisesRegex(ValueError, "roll_window"):
                make_roll_env(Wire([]), bullet_geometry=True, roll_window=version)
        with self.assertRaisesRegex(ValueError, "bullet_geometry"):
            make_roll_env(Wire([]), roll_window=1)
        with self.assertRaises(ValueError):
            full_roll_features(frame([shot(np.nan)]))
        r = frame()
        r["room"]["dims_x"] = 19
        with self.assertRaises(ValueError):
            full_roll_features(r)

    def test_default_and_combined_switches(self):
        path = rp.ROOT/"artifacts/adr153_velocity/check_20261226_0906/run/kin/0/wire.jsonl"
        if not path.is_file():
            self.skipTest("Local ADR-153 wire required")
        outputs = []
        for opts in ({}, {"roll_window": 0}, {"roll_window": 1}):
            env = make_roll_env(Wire([]), roster=0, shot_velocity=1, walk_bounds=1,
                                horizon=15., bullet_geometry=True, **opts)
            try:
                for _ in range(2):
                    events = rp.read_rows(path)
                    env.base.client = verify_wire(events, True)
                    x, info = env.reset()
                    self.assertFalse(x[:, 16:64].any())
                    self.assertEqual(info.get("roll_window", 0), opts.get("roll_window", 0))
                    self.assertEqual("roll_transition" in info, bool(opts.get("roll_window")))
                    first = next(e["request"] for e in events if e["kind"]=="send" and not e["request"]["reset"])
                    y, reward, done, truncated, info = env.step([first["move"], first["roll"]])
                    if opts.get("roll_window"):
                        self.assertEqual(info.pop("roll_window"), 1)
                        self.assertEqual(len(info.pop("roll_transition")), 8)
                    outputs.append((y, (info, reward, done, truncated)))
            finally:
                env.close()
        for i, (y, rest) in enumerate(outputs):
            self.assertEqual(rest, outputs[0][1])
            cols = 71 if i < 4 else 69
            np.testing.assert_array_equal(y[:, :cols], outputs[0][0][:, :cols])
