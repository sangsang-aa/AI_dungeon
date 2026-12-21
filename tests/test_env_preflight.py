import unittest
from unittest.mock import Mock, patch

from scripts.adr091_env import candidate_score, inversions, longest_stop, metrics, reward_reference
from etg_gym.env import EtgGymEnv, compute_dt_reward


def frame(seq, t, protected=False):
    return dict(time=t, last_action_seq=seq, reset_ack_seq=seq, reset_ok=True,
                player=dict(x=11.25, y=11.125, hp=3, max_hp=3, invuln=protected, rolling=False),
                room=dict(fixed=True, escape_count=0, enemies=[{}, {}, {}]),
                projectiles=dict(count=0, items=[]), events=dict(death_count=seq))


class TestArenaReset(unittest.TestCase):
    def env(self, *frames, strict=True):
        env = EtgGymEnv(strict_arena_reset=strict)
        env.client = Mock()
        env.client.recv_obs.side_effect = frames
        env.client.send_action.side_effect = [dict(seq=1), dict(seq=2)]
        env._pack_obs = lambda raw: raw
        return env

    def test_clean_start_ignores_stale_frame(self):
        env = self.env(frame(0, 0), frame(1, 1))
        _, info = env.reset()
        self.assertEqual(info["reset_wait_s"], 0.)
        self.assertEqual(env.client.send_action.call_count, 1)

    def test_fresh_ack_is_only_baseline(self):
        advanced = frame(1, 2)
        advanced["projectiles"]["count"] = 1
        advanced["player"]["x"] = 8
        env = self.env(frame(1, 1, True), frame(1, 1.1, True), advanced,
                       frame(1, 2.01), frame(2, 2.1))
        raw, info = env.reset()
        self.assertEqual(info["reset_wait_s"], 1.)
        self.assertEqual(info["reset_ack_seq"], 2)
        self.assertEqual(raw["time"], env._start_time)
        self.assertEqual(env._start_death_count, 2)
        self.assertEqual(list(env._pos_history), [(11.25, 11.125)])
        self.assertTrue(all(c.kwargs["reset"] == 1 for c in env.client.send_action.call_args_list))
        self.assertEqual(env._prev_game_time, 2.1)

    def test_no_unbounded_retries(self):
        env = self.env(frame(1, 1, True), frame(1, 2), frame(2, 2.1, True))
        with self.assertRaisesRegex(RuntimeError, "Invalid fixed arena"):
            env.reset()
        self.assertIsNone(env.last_raw_obs)

    def test_timeout(self):
        env = self.env(frame(1, 1, True))
        with patch("etg_gym.env.time.monotonic", side_effect=[0., .1, 6.]):
            with self.assertRaisesRegex(RuntimeError, "invulnerability"):
                env.reset()

    def test_invalid_ack_or_arena(self):
        for update in [dict(reset_ok=False), dict(reset_ack_seq=2), dict(last_action_seq=2),
                       dict(projectiles=dict(count=1, items=[])), dict(player=dict(invuln=None))]:
            with self.subTest(update=update), self.assertRaises(RuntimeError):
                self.env(frame(1, 1) | update).reset()

    def test_other_clients_keep_original_reset(self):
        env = self.env(frame(1, 1, True), strict=False)
        raw, info = env.reset()
        self.assertTrue(raw["player"]["invuln"])
        self.assertNotIn("reset_wait_s", info)


class TestPreflight(unittest.TestCase):
    def test_identical_current_position_different_credit(self):
        # Same last step and position, different direction history.
        line = [(x / 2, 0) for x in range(9)]
        pace = [(4 - x % 2 / 2, 0) for x in range(9)]
        self.assertEqual(line[-2:], pace[-2:])
        for history, net, coherence in ((line, 4., 1.), (pace, 0., 0.)):
            expected = reward_reference(history, .07, .5, 0)
            actual = compute_dt_reward(.07, 0., 2.5, 3., 0, displacement=.5,
                                       net_disp=net, coherence=coherence)[0]
            self.assertAlmostEqual(actual, expected)
        self.assertGreater(reward_reference(line, .07, 0, 0), reward_reference(pace, .07, 0, 0))

    def test_pair_count_and_damage_priority(self):
        rows = [dict(damage=d, score=s) for d, s in [(0, 1), (1, 2), (1, 0)]]
        self.assertEqual(inversions(rows, "score"), dict(comparable=2, worse_scores_more=1))
        self.assertGreater(candidate_score(60., 0., 0.), candidate_score(60., 60., .5))

    def test_single_action(self):
        result = metrics([7] * 10, 10)
        self.assertEqual(result, dict(entropy_nats=0., dominant=1., changes=0, pinned=1.))

    def test_stop_uses_pre_hit_observation(self):
        rows = [dict(action=a, info=dict(dt=.08, damage_taken=.5 if i == 4 else 0.),
                     terminated=i == 4, obs=[[i / 4], [.4], [.2]])
                for i, a in enumerate([None, 0, 1, 0, 0])]
        self.assertIsNone(longest_stop(rows[:1]))
        self.assertEqual(longest_stop(rows), dict(first=3, last=4, steps=2, seconds=.16,
                         damage=.5, death=True, hits=[dict(step=4, stop_cost=.75, best_move_cost=.2)]))
