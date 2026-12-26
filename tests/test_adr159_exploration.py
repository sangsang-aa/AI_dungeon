import unittest
from collections import Counter
from copy import deepcopy

import numpy as np

from scripts import adr159_exploration as audit
from tests.test_adr155_tail import frame


def case(direction=3, button=1):
    return dict(eta=.15, n=1, axis=audit.bearing([-7., 0.]), action=[direction, button],
                good=[3, 7])


class ExplorationTests(unittest.TestCase):
    def test_bearing_and_earliest_not_nearest(self):
        r = frame([dict(x=10., y=11., vx=0., vy=-2., radius=.1),
                   dict(x=12., y=10., vx=-10., vy=0., radius=.1)])
        t, n, axis = audit.context(r)
        self.assertAlmostEqual(t, .164)
        self.assertEqual(n, 2)
        self.assertEqual([axis[i] for i in (0, 3, 7, 1)], ["stop", "toward", "away", "side"])

    def test_no_threat_and_receding(self):
        r = frame([dict(x=12., y=10., vx=10., vy=0., radius=.1)])
        t, n, axis = audit.context(r)
        self.assertEqual((t, n), (None, 0))
        self.assertEqual(len(set(axis)), 9)

    def test_opposite_world_axes_share_relative_count(self):
        obs = np.zeros((9, 71))
        counters = Counter()
        first = audit.visit(case(), obs, counters, False)
        other = dict(case(7), axis=audit.bearing([1., 0.]))
        second = audit.visit(other, obs, counters, False)
        self.assertEqual(first["prior"], 0)
        self.assertEqual(second["prior"], 1)
        self.assertAlmostEqual(second["bonus"], audit.BETA/np.sqrt(2))
        self.assertEqual(sum(counters.values()), 2)

    def test_query_does_not_reward_unselected_actions(self):
        obs = np.zeros((9, 71))
        counts = Counter()
        for d, b in [(0, 0), (3, 0), (7, 1)]:
            item = audit.visit(case(d, b), obs, counts, False)
            self.assertEqual(item["candidates"][3], 0)
        self.assertEqual(audit.visit(case(), obs, counts, False)["prior"], 0)
        self.assertEqual(len(counts), 4)
        self.assertEqual(audit.visit(case(), obs, Counter(), False)["prior"], 0)

    def test_refinement_and_no_future_label(self):
        obs = np.ones((9, 71))
        counts = Counter()
        audit.visit(case(), obs, counts, True)
        obs[3, 70] = 0
        self.assertEqual(audit.visit(case(), obs, counts, True)["prior"], 0)
        obs[3, 67] = .09
        self.assertEqual(audit.visit(case(), obs, counts, True)["prior"], 0)
        changed = dict(case(), hit=12, effective=False, good=[])
        self.assertEqual(audit.visit(changed, obs, counts, True)["prior"], 1)

    def test_forced_stop_cannot_roll(self):
        with self.assertRaises(AssertionError):
            audit.count_key(case(), np.zeros((9, 71)), 0, 1, False)

    def test_temporal_intervention_rebuilds_history(self):
        rows = []
        for i in range(7):
            r = frame([dict(x=12.-.2*i, y=10., vx=-6., vy=0., radius=.1)])
            r["player"].update(hp=3., invuln=False)
            current = audit.features(r, 3, .2)
            past = [rows[max(0, i-k)]["obs"][:, :16] if i else current for k in audit.rp.LAGS]
            obs = np.column_stack([current, *(current-x for x in past), np.ones((9, 4), "f"),
                                   audit.bullet_roll_features(r)])
            rows.append(dict(raw=r, obs=obs))
        saved = deepcopy(rows[-1]["obs"])
        original, walk, roll, both = audit.intervention(rows, 6, {})
        np.testing.assert_array_equal(saved, rows[-1]["obs"])
        np.testing.assert_array_equal(saved, original)
        np.testing.assert_array_equal(walk[:, :64], both[:, :64])
        np.testing.assert_array_equal(roll[:, :64], original[:, :64])
        np.testing.assert_array_equal(both[:, 64:68], original[:, 64:68])
        np.testing.assert_array_equal(walk[:, 68:], original[:, 68:])
        self.assertTrue(np.all(both[:, 68:70] == 0.))
        self.assertTrue(np.any(both[:, 16:64] != original[:, 16:64]))
        self.assertTrue(np.all(both[:, [11, 27, 43, 59]] == 0.))
        rows[-1]["obs"][1, 17] += .1
        with self.assertRaises(AssertionError):
            audit.intervention(rows, 6, {})

    def test_direction_mass_and_joint(self):
        m = np.array([[.2]+[.1]*8])
        q = np.array([[0.]+[.3]*8])
        out = audit.direction_summary([case()], m, q)
        self.assertAlmostEqual(out["candidate"]["move"], .2)
        self.assertAlmostEqual(out["candidate"]["joint"], .06)
        self.assertAlmostEqual(out["toward"]["move"], out["toward"]["uniform"])
        self.assertAlmostEqual(sum(out[k]["move"] for k in audit.LABELS), 1.)
        self.assertEqual(out["stop"]["joint"], 0.)

    def test_rotate_all_lags_but_not_scene(self):
        x = np.arange(9*71, dtype=np.float32).reshape(1, 9, 71)
        y = audit.rotate_history(x, 3)
        np.testing.assert_array_equal(audit.rotate_history(y, 5), x)
        np.testing.assert_array_equal(y[:, 0], x[:, 0])
        indices = [5, 6, 21, 22, 37, 38, 53, 54]
        for col in range(71):
            self.assertEqual(y[0, 4, col], x[0, 1 if col in indices else 4, col])
