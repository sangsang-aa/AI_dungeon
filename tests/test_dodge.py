import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from etg_gym.dodge import DodgeTracker
from etg_gym.outcome import outcome_step


def frame(i=0, time=0., rolling=False, **flags):
    event = dict(id=i, vulnerable=bool(i), crossed=bool(i), matched=bool(i),
                 contact=False, threats=2 if i else 0)
    event.update(flags)
    return dict(events=dict(roll=event), time=time, reset_ack_seq=4,
                player=dict(rolling=rolling, invuln=rolling))


OK = outcome_step(0., .1, 3., 3., False)
HIT = outcome_step(0., .1, 3., 2.5, False)


class DodgeTests(unittest.TestCase):
    def setUp(self):
        self.tracker = DodgeTracker(frame())

    def roll(self, i=1, hit=-1, **flags):
        return [self.tracker.step(frame(i, i + j / 10, j < 3, **flags), HIT if j == hit else OK)
                for j in range(8)]

    def test_delay_once_and_opt_in(self):
        rows = self.roll()
        self.assertEqual([j for j, r in enumerate(rows) if r.effective], [5])
        self.assertEqual(rows[5].training_reward(OK), OK.reward)
        self.assertEqual(rows[5].training_reward(OK, enabled=True), OK.reward + .02)

    def test_bad_rolls(self):
        for flags in (dict(matched=False, crossed=False, threats=0), dict(matched=False),
                      dict(contact=True), dict(vulnerable=False), dict(hit=0), dict(hit=2),
                      dict(hit=3), dict(hit=5)):
            with self.subTest(flags=flags):
                self.tracker = DodgeTracker(frame())
                self.assertFalse(any(r.effective or r.candidate_bonus for r in self.roll(**flags)))

    def test_cap_and_reset(self):
        bonuses = [sum(r.candidate_bonus for r in self.roll(i)) for i in range(1, 8)]
        self.assertEqual(bonuses, [.02] * 5 + [0., 0.])
        self.assertEqual(self.tracker.effective, 7)
        self.tracker = DodgeTracker(frame())
        self.assertEqual(self.roll()[5].candidate_bonus, .02)

    def test_terminal(self):
        for final in (outcome_step(0., .1, 3., 3., True), outcome_step(59.9, .1, 3., 3., False)):
            tracker = DodgeTracker(frame())
            tracker.step(frame(1, .1, True), OK)
            tracker.step(frame(1, .2), OK)
            self.assertFalse(tracker.step(frame(1, .4), final).effective)
            with self.assertRaises(ValueError):
                tracker.step(frame(1, .5), OK)

    def test_interrupted(self):
        self.tracker.step(frame(1, .1, True), OK)
        self.tracker.step(frame(1, .2), OK)
        self.assertFalse(self.tracker.step(frame(2, .3, True), OK).effective)
        self.assertFalse(self.tracker.step(frame(2, .4), OK).effective)
        self.assertEqual(self.tracker.effective, 0)

    def test_missing_stale_or_contradictory(self):
        for raw in ({}, frame(1), frame(0, rolling=True)):
            with self.assertRaises(ValueError):
                DodgeTracker(raw)
        for raw in (frame(2, rolling=True), frame(1, rolling=True, crossed=False),
                    frame(1, rolling=True, threats=0), dict(frame(), reset_ack_seq=7)):
            with self.assertRaises(ValueError):
                self.tracker.step(raw, OK)
        self.tracker.step(frame(1, .1, True), OK)
        with self.assertRaises(ValueError):
            self.tracker.step(frame(1, .2, True, matched=False), OK)
