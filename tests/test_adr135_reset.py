"""ADR-135 second-round strict reset: wait out rolling/invuln residue, then one clean reset."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from etg_gym.env import EtgGymEnv


def frame(seq, t, *, roll=False, invuln=False, hp=3, enemies=3, shots=0, **overrides):
    raw = dict(
        time=t, last_action_seq=seq, reset_ack_seq=seq, reset_ok=True,
        player=dict(x=11.25, y=11.125, hp=hp, max_hp=3, invuln=invuln, rolling=roll),
        room=dict(fixed=True, escape_count=0, enemies=[{} for _ in range(enemies)]),
        projectiles=dict(count=shots, items=[]),
        events=dict(death_count=seq),
    )
    raw.update(overrides)
    return raw


class TestAdr135ResetWait(unittest.TestCase):
    def env(self, *frames, strict=True):
        env = EtgGymEnv(strict_arena_reset=strict)
        env.client = Mock()
        env.client.recv_obs.side_effect = list(frames)
        env.client.send_action.side_effect = [dict(seq=i) for i in range(1, 8)]
        env._pack_obs = lambda raw: raw
        return env

    def test_clean_start_does_not_wait_or_retry(self):
        env = self.env(frame(1, 1.0))
        raw, info = env.reset()
        self.assertEqual(info["reset_wait_s"], 0.)
        self.assertEqual(env.client.send_action.call_count, 1)
        self.assertEqual(raw["reset_ack_seq"], 1)

    def test_rolling_residue_waits_then_one_clean_reset(self):
        env = self.env(
            frame(1, 1.0, roll=True),
            frame(1, 1.1, roll=True),
            frame(1, 1.3),
            frame(2, 2.0),
        )
        raw, info = env.reset()
        self.assertAlmostEqual(info["reset_wait_s"], 0.3)
        self.assertEqual(env.client.send_action.call_count, 2)
        self.assertEqual([c.kwargs["reset"] for c in env.client.send_action.call_args_list], [1, 1])
        self.assertEqual(raw["reset_ack_seq"], 2)
        self.assertEqual(raw["time"], 2.0)
        self.assertEqual(env._start_time, 2.0)
        self.assertEqual(env._prev_game_time, 2.0)

    def test_waits_for_both_invuln_and_rolling_to_clear(self):
        env = self.env(
            frame(1, 1.0, invuln=True, roll=True),
            frame(1, 1.2, invuln=False, roll=True),
            frame(1, 1.3, invuln=True, roll=False),
            frame(1, 1.5, invuln=False, roll=False),
            frame(2, 2.0),
        )
        raw, info = env.reset()
        self.assertAlmostEqual(info["reset_wait_s"], 0.5)
        self.assertEqual(env.client.send_action.call_count, 2)
        self.assertEqual(raw["reset_ack_seq"], 2)

    def test_invuln_only_still_waits(self):
        env = self.env(
            frame(1, 1.0, invuln=True),
            frame(1, 1.4, invuln=False),
            frame(2, 2.0),
        )
        raw, info = env.reset()
        self.assertAlmostEqual(info["reset_wait_s"], 0.4)
        self.assertEqual(env.client.send_action.call_count, 2)

    def test_wait_frame_ack_or_time_invalid_rejected(self):
        bad_frames = {
            "last_action_seq": frame(1, 1.2, last_action_seq=0),
            "reset_ack_seq": frame(1, 1.2, reset_ack_seq=0),
            "same_time": frame(1, 1.0),
            "backwards_time": frame(1, 0.9),
        }
        for name, bad in bad_frames.items():
            with self.subTest(name=name):
                env = self.env(frame(1, 1.0, roll=True), bad,
                               frame(2, 2.0), frame(3, 3.0))
                with self.assertRaisesRegex(RuntimeError, "Invalid observation during reset wait"):
                    env.reset()
                self.assertEqual(env.client.send_action.call_count, 1)

    def test_invalid_intermediate_frame_cannot_be_hidden_by_clean_end(self):
        for bad in (frame(1, 1.4, roll=True, last_action_seq=2),
                    frame(1, 1.4, invuln=True, reset_ack_seq=0),
                    frame(1, 1.1, roll=True)):
            with self.subTest(bad=bad):
                env = self.env(frame(1, 1., roll=True), frame(1, 1.3, roll=True),
                               bad, frame(1, 1.7), frame(2, 2.))
                with self.assertRaisesRegex(RuntimeError, "Invalid observation during reset wait"):
                    env.reset()
                self.assertEqual(env.client.send_action.call_count, 1)

    def test_late_clean_frame_does_not_send_another_reset(self):
        env = self.env(frame(1, 1., roll=True), frame(1, 1.2))
        with patch("etg_gym.env.time.monotonic", side_effect=[0., .1, 1., 6.]):
            with self.assertRaisesRegex(RuntimeError, "Timed out during reset wait"):
                env.reset()
        self.assertEqual(env.client.send_action.call_count, 1)

    def test_timeout_while_still_rolling(self):
        env = self.env(frame(1, 1.0, roll=True), frame(1, 1.1, roll=True))
        with patch("etg_gym.env.time.monotonic", side_effect=[0., .1, 1.0, 6.0]):
            with self.assertRaisesRegex(
                    RuntimeError,
                    "Timed out waiting for post-hit invulnerability or rolling to end"):
                env.reset()
        self.assertEqual(env.client.send_action.call_count, 1)

    def test_second_reset_still_dirty_rejected_without_retry(self):
        for dirty in (dict(roll=True), dict(invuln=True)):
            with self.subTest(dirty=dirty):
                env = self.env(
                    frame(1, 1.0, roll=True),
                    frame(1, 1.2),
                    frame(2, 2.0, **dirty),
                    frame(3, 3.0),
                )
                with self.assertRaisesRegex(RuntimeError,
                                            "Invalid fixed arena start after soft reset"):
                    env.reset()
                self.assertEqual(env.client.send_action.call_count, 2)

    def test_second_reset_ack_mismatch_rejected(self):
        for bad in (dict(last_action_seq=1), dict(reset_ack_seq=1)):
            with self.subTest(bad=bad):
                env = self.env(
                    frame(1, 1.0, roll=True),
                    frame(1, 1.2),
                    frame(2, 2.0, **bad),
                    frame(3, 3.0),
                )
                with self.assertRaisesRegex(RuntimeError,
                                            "Unexpected action or acknowledgement"):
                    env.reset()
                self.assertEqual(env.client.send_action.call_count, 2)

    def test_non_strict_mode_keeps_original_behavior(self):
        env = self.env(frame(1, 1.0, roll=True), strict=False)
        raw, info = env.reset()
        self.assertTrue(raw["player"]["rolling"])
        self.assertNotIn("reset_wait_s", info)
        self.assertEqual(env.client.send_action.call_count, 1)


if __name__ == "__main__":
    unittest.main()
