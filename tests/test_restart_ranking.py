import json
import unittest

import numpy as np

from scripts.adr107_restart import ranking, stop_paths


class RestartRanking(unittest.TestCase):
    def test_total_movement_can_exceed_top_stop(self):
        p = np.array([.30, .20, .10, .10, .10, .05, .05, .05, .05])
        s = ranking(np.log(p), 2, np.array([1, 3]))
        self.assertEqual((s["top"], s["best_move"], s["action_rank"]), (0, 1, 3))
        self.assertAlmostEqual(s["move"], .70)
        self.assertAlmostEqual(s["safe_move"], .30)
        self.assertAlmostEqual(s["stop_margin"], np.log(1.5))

    def test_movement_leads_with_another_direction(self):
        s = ranking(np.log([.2, .3, .5]), 1, np.array([2]))
        self.assertEqual((s["top"], s["action_rank"]), (2, 2))
        self.assertLess(s["stop_margin"], 0)

    def test_exit_is_not_counted_as_a_recorded_stop(self):
        s = stop_paths(np.log([.2, .5, .4, .1, .7]), np.array([2, 0, 0, 3, 4]),
                       1, np.array([3]))
        self.assertEqual(s["observed_stops"], 2)
        self.assertEqual(json.loads(json.dumps(s, allow_nan=False)), s)
        self.assertAlmostEqual(s["all_observed_stops"], .2)
        self.assertAlmostEqual(s["reach"][0], .2)
        self.assertAlmostEqual(s["through"][0], .02)
        self.assertAlmostEqual(s["windows"][0]["hold_given_entry"], .1)

    def test_separate_windows_include_final_hit_but_not_intervening_steps(self):
        s = stop_paths(np.log([.5, .4, .3, .1]), np.zeros(4, int), 0, np.array([0, 1, 3]))
        self.assertEqual(s["reach"][0], 1.)
        self.assertEqual(s["observed_stops"], 4)
        self.assertAlmostEqual(s["all_observed_stops"], .006)
        self.assertAlmostEqual(s["windows"][0]["hold_given_entry"], .2)
        self.assertAlmostEqual(s["windows"][1]["hold_given_entry"], .1)
        self.assertAlmostEqual(s["reach"][-1], .06)
