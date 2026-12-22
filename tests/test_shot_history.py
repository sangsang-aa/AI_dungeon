import unittest

import numpy as np

from scripts.adr129_shot_history import auc, future, inputs, new_bullets, timeline


def bullet(x=0., vx=8.):
    return dict(x=x, y=0., vx=vx, vy=0.)


def frame(t, *shots):
    return dict(t=t, player=dict(x=0., y=1.), projectiles=shots,
                enemies=[dict(x=x, y=0., vx=0., vy=0.) for x in (0., 4., 8.)])


class ShotHistory(unittest.TestCase):
    def test_replacement_despite_equal_count(self):
        births, _, recent, _, stats, *_ = timeline(
            [frame(0, bullet()), frame(.1, bullet(4., -8.))])
        self.assertEqual(births.tolist(), [0, 1])
        self.assertEqual(stats["not_in_net_increase"], 1)
        self.assertEqual(recent[:, 0].tolist(), [0, 1])

    def test_matching_velocity_requires_continuity(self):
        initial = frame(0, bullet())
        self.assertEqual(new_bullets(initial, frame(.1, bullet(.8))), ([], [0.]))
        self.assertEqual(new_bullets(initial, frame(.1, bullet(4.))), ([bullet(4.)], []))
        with self.assertRaises(AssertionError):
            new_bullets(initial, frame(.1, bullet(.8), bullet(4.)))

    def test_ambiguous_bullet_counts_globally_only(self):
        births, _, recent, ages, stats, *_ = timeline(
            [frame(0), frame(.1, bullet(2.), bullet(4., -8.))])
        self.assertEqual((births[1], recent[1, 0], stats["ambiguous"]), (2, 2, 1))
        self.assertEqual(ages[1].reshape(3, 16).argmax(1).tolist(), [15, 0, 15])

    def test_exact_time_boundaries_and_reset(self):
        rows = [frame(1.), frame(1.1, bullet()), frame(1.3), frame(4.1)]
        _, _, recent, ages, *_ = timeline(rows)
        self.assertEqual(recent[2, 1], 1)
        self.assertEqual(recent[3].sum(), 0)
        self.assertEqual(ages[3, 15], 1)
        _, _, recent, ages, *_ = timeline(rows[1:])
        self.assertEqual(recent.sum(), 0)
        self.assertEqual(ages[:, 15].sum(), 3)

    def test_future_is_exclusive_of_now_and_inclusive_of_last_step(self):
        births = np.array([1, 0, 0, 1, 0, 0])
        self.assertEqual(future(births, 2).tolist(), [0, 1, 1, 0, -1])
        self.assertEqual(future(births).tolist(), [-1]*5)
        self.assertEqual(future(births, 1).tolist(), births[1:].tolist())

    def test_features_use_only_prefix_and_pad_from_own_first_row(self):
        rows = [frame(0), frame(.1, bullet()), frame(.2), frame(.3, bullet(4.))]
        x = np.arange(4*144, dtype=np.float32).reshape(4, 9, 16)
        prev = np.array([0, 2, 3, 4])

        def design(s):
            _, enemy, recent, ages, *_ = timeline(rows[s])
            return inputs(x[s], prev[s], enemy, recent, ages)

        full = design(slice(None))
        for k, prefix in design(slice(0, 3)).items():
            np.testing.assert_array_equal(full[k][:3], prefix)
        tail = design(slice(2, None))
        self.assertFalse(tail["history"][0, 144:].any())
        self.assertFalse(tail["timing"][0, -15:].any())
        self.assertEqual(tail["actions"][0, :-1].reshape(7, 9).argmax(1).tolist(), [3]*7)

    def test_auc_ties_and_single_class(self):
        self.assertEqual(auc(np.array([1, 0, 0]), np.array([.8, .8, .2])), .75)
        for label in (0, 1):
            self.assertIsNone(auc(np.array([label]), np.array([.5])))
