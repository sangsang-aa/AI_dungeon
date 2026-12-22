import unittest

import numpy as np

from scripts.adr123_timing import stop_runs, summarize, surprise


class HumanTiming(unittest.TestCase):
    def test_history_excludes_entire_scored_game(self):
        scores, _ = surprise([0, 0, 0, 0], [0, 2, 0, 3], [1, 1, 2, 2])
        np.testing.assert_allclose(scores, -np.log([.2, .1, .2, .1]))

    def test_age_restarts_at_boundary_and_saturates(self):
        scores, _ = surprise([0]*14, [0]*14, [1]*7+[2]*7)
        np.testing.assert_allclose(scores[:7], -np.log([.2]*5+[3/11]*2))
        np.testing.assert_allclose(scores[:7], scores[7:])

    def test_early_then_silent_and_no_response(self):
        events = [dict(action=a, risk=i in (1, 2, 5, 6), hit=False, displacement=i == 3)
                  for i, a in enumerate([0, 0, 3, 3, 0, 2, 0])]
        runs = list(stop_runs([0, 0, 0, 3, 3, 0, 2], events, [2, 0, 0, 3, 0, 0, 2]))
        result = summarize(runs)
        self.assertEqual(result["missed_leads"], {"2": 1, "none": 1})
        self.assertEqual(result["risk_to_suggestion"], {"none": 2})
        self.assertEqual(result["exit_to_displacement"], {"1": 1, "none": 1})
        self.assertEqual(result["before_risk"], 1)

    def test_truncation_is_not_a_miss(self):
        events = [dict(action=0, risk=True, hit=False, displacement=0.)]
        result = summarize(list(stop_runs([0], events, [0])))
        self.assertEqual(result["censored_risk"], 1)
        self.assertEqual(result["missed_leads"], {})
