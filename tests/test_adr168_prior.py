import unittest

import torch

from etg_gym.roll_split import SplitActions
from scripts.adr168_prior import decision, screen, variant


class PriorTests(unittest.TestCase):
    def setUp(self):
        self.base = SplitActions(torch.tensor([[.4, .6]], dtype=torch.double).log(),
                                 torch.zeros(1, 9, dtype=torch.double).log_softmax(1),
                                 torch.arange(8, dtype=torch.double)[None].log_softmax(1))
        self.scores = torch.zeros_like(self.base.roll)
        self.scores[0, 0] = 1.
        self.trained = self.base.replace_roll(self.base.roll+self.scores)

    def test_learned_direction_and_reset_differ(self):
        removed = decision(variant(self.base, self.trained, self.scores, 0.), 0, 1)
        reset = decision(variant(self.base, self.trained, self.scores, None), 0, 1)
        self.assertTrue(removed["selected"])
        self.assertEqual(reset["ties"], 8)
        self.assertFalse(reset["selected"])
        self.assertAlmostEqual(reset["threshold"], 8/17)

    def test_direction_can_win_while_walking(self):
        self.trained.branch = torch.tensor([[.99, .01]], dtype=torch.double).log()
        s = decision(variant(self.base, self.trained, self.scores, 0.), 0, 1)
        self.assertTrue(s["unique_top"])
        self.assertFalse(s["selected"])
        self.assertGreater(s["threshold"], s["gate"])

    def test_reject_locks_and_drift(self):
        with self.assertRaises((ValueError, RuntimeError, AssertionError)):
            variant(self.base, self.trained, -self.scores, 1.)
        self.trained.branch[0, 1] = -torch.inf
        with self.assertRaises((ValueError, RuntimeError, AssertionError)):
            variant(self.base, self.trained, self.scores, .5)

    def test_screen_vetoes_stop_and_contact(self):
        a = dict(cases={}, quiet=dict(rolls=2), threat=dict(stops=1))
        b = dict(a, cases={"x": dict(event="success", selected=True)})
        self.assertTrue(screen(a, b))
        self.assertFalse(screen(a, dict(b, threat=dict(stops=2))))
        b["cases"]["y"] = dict(event="contact", selected=True)
        self.assertFalse(screen(a, b))
