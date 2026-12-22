import gc
import unittest
from unittest.mock import Mock

from scripts.adr098_preflight import failures, stop_damage
from scripts.adr099_sync import TraceClient, bounded_capture


def frame(seq, ack):
    return dict(seq=seq, last_action_seq=ack)


class Sync(unittest.TestCase):
    def test_tap_separates_ack_wait_and_wire_gap(self):
        base = Mock(seq=11)
        base.recv_obs.side_effect = [frame(50, 10), frame(51, 10), frame(52, 11),
                                     frame(54, 11), frame(55, 12), TimeoutError()]
        client = TraceClient(base)
        client.recv_obs()
        base.send_action.return_value = dict(seq=11, reset=0)
        client.send_action(move=0)
        self.assertEqual([client.recv_obs()["seq"] for _ in range(4)], [51, 52, 54, 55])
        with self.assertRaises(TimeoutError):
            client.recv_obs()
        frames = [e for e in client.events if e["kind"] == "recv"]
        self.assertEqual([e["status"] for e in frames], ["reset", "old", "match", "match", "future"])
        self.assertEqual([e["gap"] for e in frames], [False, False, False, True, False])
        self.assertEqual(client.events[-1]["kind"], "read_error")
        self.assertEqual(base.recv_obs.call_count, 6)

    def test_gc_restored_even_after_error(self):
        was_enabled = gc.isenabled()
        with self.assertRaises(ValueError):
            with bounded_capture():
                with bounded_capture():
                    self.assertFalse(gc.isenabled())
                self.assertFalse(gc.isenabled())
                raise ValueError
        self.assertEqual(gc.isenabled(), was_enabled)

    def test_second_hit_in_one_stop_is_failure(self):
        streak = stop_damage(0, 0, .5)
        self.assertEqual(stop_damage(streak, 1, .5), 0)
        streak = stop_damage(streak, 0, 0)
        streak = stop_damage(streak, 0, .5)
        self.assertEqual(failures("det", dict(reason="running", peak_stop_hits=streak)),
                         ["repeated_stop_hits"])

    def test_full_survival_does_not_override_behavior(self):
        data = dict(reason="timeout", changes=10, peak_stop_hits=1, dominant=.8, pinned=.1,
                    changed_without_risk=2)
        self.assertEqual(failures("sampled", data), [])
        data.update(dominant=.81, pinned=.11, changes=0)
        self.assertEqual(failures("sampled", data), ["changes", "dominance", "stuck"])
        self.assertEqual(failures("corner", data), ["blind_survival"])
