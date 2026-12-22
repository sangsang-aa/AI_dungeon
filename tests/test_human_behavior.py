import unittest

import numpy as np

from scripts.adr119_human_behavior import compare, human_events, measure


def frame(action, x=10., hp=3., shots=None):
    return dict(info=dict(human_move=action), player=dict(x=x, y=10., hp=hp),
                room=dict(dims_x=20, dims_y=20), projectiles=shots or [])


class HumanBehavior(unittest.TestCase):
    def test_excluded_prefix_keeps_history_and_first_target(self):
        rows = [frame(0) for _ in range(7)] + [frame(3, 10.25, 2.5)]
        e, = human_events(rows, 6)
        self.assertEqual((e["prior"], e["action"], e["displacement"], e["hit"]), (7, 3, .25, True))
        self.assertEqual(e["label"], "other_move")

    def test_use_current_state_and_previous_heading(self):
        threat = [dict(x=12., y=10.)]
        e, = human_events([frame(3, shots=threat), frame(0)], 0)
        self.assertEqual(e["label"], "brake")
        e, = human_events([frame(3), frame(0, shots=threat)], 0)
        self.assertEqual(e["label"], "observe")

    def test_window_is_local_and_reset_is_not_a_command(self):
        rows = [frame(0), frame(0, shots=[dict(x=8., y=10., vx=7.)]), frame(0)]
        events = human_events(rows, 0)
        exit_step = human_events([frame(0), frame(1)], 0)
        result = measure([("a", 0, events), ("b", None, exit_step)])
        self.assertEqual(result["observation_to_risk"]["truncated"], 1)
        self.assertEqual(result["totals"]["starts"], 0)
        self.assertEqual(result["totals"]["switches"], 0)

    def test_same_state_probabilities_and_directions(self):
        p = np.array([[.25, .65, .1], [.3, .2, .5], [0., 1., 0.]])
        d = compare(p, np.array([0, 2, 0]), np.array([2, 2, 1]), np.array([True, True, False]))
        self.assertEqual((d["n"], d["top_exact"], d["expected_exact"]), (2, 1, .6))
        self.assertEqual((d["human_repeat"], d["expected_repeat"], d["expected_stop"]), (1, .75, .55))
