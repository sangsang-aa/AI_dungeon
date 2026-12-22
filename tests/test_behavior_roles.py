import unittest

import numpy as np

from scripts.adr118_behavior import classify, responses


class BehaviorRoles(unittest.TestCase):
    def setUp(self):
        self.b = np.ones((9, 9, 6))
        self.e = self.b.copy()

    def label(self, previous, action, invulnerable=False):
        return classify(self.b, self.e, invulnerable, previous, action)

    def test_clear_stop_braking_and_turning(self):
        self.assertEqual(self.label(0, 0), ("observe", None, False, False))
        self.assertEqual(self.label(0, 1)[0], "other_move")
        self.b[1, 1, 5] = 0
        self.assertEqual(self.label(1, 0), ("brake", "bullet", False, False))
        self.assertEqual(self.label(1, 2)[0], "redirect")
        self.assertEqual(self.label(1, 1)[0], "other_move")

    def test_sources_and_urgency(self):
        self.e[0, 0, 3] = -1
        self.assertEqual(self.label(0, 0), ("exposed_stop", "enemy", True, False))
        self.b[0, 0, 2] = 0
        self.assertEqual(self.label(0, 1), ("escape", "bullet+enemy", True, True))
        self.assertEqual(self.label(0, 1, True), ("invulnerable", None, False, False))

    def test_direction_must_have_a_clear_continuation(self):
        self.b[1, :, 1] = 0
        self.assertEqual(self.label(0, 1)[0], "exposed_move")
        self.b[:, :, 1] = 0
        self.assertEqual(self.label(0, 0), ("no_clear_move", "bullet", False, False))
        self.b[2, 3, 1] = 1
        self.assertEqual(self.label(0, 2)[0], "escape")
        self.assertEqual(self.label(0, 1)[0], "exposed_move")

    def test_transition_deduplication_and_episode_boundary(self):
        obs = dict(label="observe", risk=False, prior=0, action=0)
        risk = dict(label="exposed_stop", risk=True, prior=1, action=0)
        go = dict(label="escape", risk=True, prior=1, action=2, displacement=.25)
        self.assertEqual(list(responses([obs, go])), [("immediate", .25)])
        self.assertEqual(list(responses([obs, risk, dict(go, prior=2)])), [("delayed", .25)])
        same = [obs, risk, dict(obs, prior=2), dict(risk, prior=3)]
        self.assertEqual(list(responses(same)), [("held", None)])
        self.assertEqual(list(responses([obs, risk])), [("truncated", None)])
        self.assertFalse(list(responses([go])))
