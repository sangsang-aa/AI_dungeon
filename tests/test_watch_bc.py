import unittest

from scripts.adr113_watch import stop_runs


def tape(*actions):
    return [dict(action=a, info=dict(credited_dt=.07, displacement=.3 if a else 0.))
            for a in (None, *actions)]


class WatchBC(unittest.TestCase):
    def test_opening_and_unfinished_stop(self):
        first, last = stop_runs(tape(0, 0, 2, 3, 6, 0))
        self.assertEqual((first["first"], first["last"], first["seconds"]), (1, 2, .14))
        self.assertEqual((first["restart"], first["reverse"], first["displacement"]), (3, 5, .3))
        self.assertEqual(last["length"], 1)
        self.assertIsNone(last["restart"])
        self.assertIsNone(last["displacement"])

    def test_reversals_do_not_cross_a_stop_or_two_step_window(self):
        runs = stop_runs(tape(1, 0, 1, 0, 5, 5, 5, 1, 0, 8, 4))
        self.assertEqual([r["reverse"] for r in runs], [None, None, 11])
        self.assertEqual(stop_runs(tape(1, 5, 1)), [])
