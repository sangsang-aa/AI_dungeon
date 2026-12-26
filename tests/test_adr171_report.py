from copy import deepcopy
import unittest

from scripts.adr171_report import screen


class ReportTests(unittest.TestCase):
    def test_two_modes_and_strict_rate(self):
        ref = dict(full=2, episodes=2, effective=1, damage=1., stop_hits=0, contacts=0,
                   idle=20, starts=24)
        self.assertTrue(screen(ref, deepcopy(ref)))
        for override in (dict(episodes=1), dict(full=1), dict(effective=0), dict(stop_hits=1),
                         dict(contacts=1), dict(damage=1.5), dict(idle=22)):
            self.assertFalse(screen(ref, dict(ref, **override)))
            self.assertFalse(screen(dict(ref, **override), ref))
