import unittest

from scripts.adr112_starts import compare, departures, direction


def audit_tape(actions, old, new, episode=1, hit=None, shift=None):
    rows = [dict(episode=episode, seq=i+100, t=i*.07, info=dict(human_move=a),
                 player=dict(x=float(shift is not None and i >= shift), y=0.,
                             hp=3. - .5*(hit is not None and i >= hit)))
            for i, a in enumerate(actions)]
    return [dict(e, near=False, risk=False) for e in departures(rows, old, new)]


class StartTiming(unittest.TestCase):
    def test_direction_wrap_and_missing(self):
        self.assertEqual(direction(1, 8), "adjacent")
        self.assertEqual(direction(8, 1), "adjacent")
        self.assertEqual(direction(2, 8), "other")
        self.assertEqual(direction(2, 2), "same")
        self.assertIsNone(direction(0, 2))
        self.assertIsNone(direction(3, None))

    def test_disjoint_windows_and_same_seq_in_different_games(self):
        a = audit_tape([0]*6+[1], [1, 1, 0, 0, 0, 1], [0, 2, 0, 1, 1, 1])
        b = audit_tape([0, 0, 1], [0, 0], [2, 1], episode=2)
        result = compare(a+b, 6)
        self.assertEqual(result["frames"], dict(both=1, removed=1, added=3, neither=1))
        self.assertEqual(result["affected_runs"], dict(both=1, added=1))
        self.assertEqual(result["groups"]["zero"]["windows"]["n"], 3)
        self.assertEqual(result["groups"]["zero"]["runs"]["n"], 2)
        self.assertEqual(result["new_runs"]["n"], 1)
        self.assertEqual(result["starts"]["zero"]["added_with_earlier_prediction"], 1)

    def test_first_prediction_cannot_be_replaced_by_later_correct_direction(self):
        tape = audit_tape([0, 0, 0, 1, 0, 1], [0, 0, 1, 0, 0], [5, 1, 1, 0, 1])
        stats = compare(tape, 2)["starts"]
        zero = stats["zero"]
        self.assertEqual(zero["correct"], 2)
        self.assertEqual(zero["earlier_prediction"], 1)
        self.assertEqual(zero["first_by_max_lead"]["1"]["n"], 1)
        self.assertEqual(zero["first_by_max_lead"]["2"], dict(n=2, same=1, adjacent=0))
        self.assertEqual(stats["original"]["first_by_max_lead"]["0"]["same"], 1)

    def test_lead_vs_command_hit_and_displacement(self):
        tape = audit_tape([0]*3+[8]*5, [0]*7, [1, 1, 0, 0, 0, 0, 0], hit=2, shift=1)
        first = tape[0]
        self.assertEqual((first["lead"], first["command"], first["displacement"]), (2, 3, 1))
        self.assertEqual((first["lead_ms"], first["command_ms"]), (140, 210))
        self.assertEqual(first["three"], "hit_before_start")
        self.assertEqual(compare(tape, 2)["groups"]["added"]["frames"]["unique_hits"], 1)

    def test_terminal_stop_is_not_a_safe_hold_or_an_exit(self):
        tape = audit_tape([0]*8, [1, 0, 0, 0, 0, 0, 1], [0]*7)
        self.assertIsNone(tape[-1]["lead"])
        self.assertEqual(tape[-1]["three"], "incomplete")
        result = compare(tape, 7)
        self.assertEqual(result["groups"]["removed"]["frames"]["six"],
                         dict(held_unhurt=1, incomplete=1))
        self.assertEqual(result["lost_runs"]["n"], 1)
        self.assertEqual(result["exits"], 0)
