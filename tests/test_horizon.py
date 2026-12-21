import unittest
from types import SimpleNamespace

import gymnasium as gym
import numpy as np
import torch

from scripts.adr096_horizon import Arena, HorizonArena, frozen


class Source(gym.Env):
    """A deterministic stream of frame metadata at the Arena boundary."""
    observation_space = Arena.observation_space
    action_space = Arena.action_space

    def __init__(self):
        self.base = SimpleNamespace(strict_arena_reset=True, client=SimpleNamespace(seq=0))
        self.player = dict(hp=3., max_hp=3., invuln=False, armor=0, rolling=False)
        self.base.last_raw_obs = dict(player=self.player)
        self.x = np.zeros((9, 16), np.float32)
        self.dt = .075
        self.changes = {}
        self.dead = False
        self.trunc = False

    def reset(self, **kwargs):
        self.base.client.seq = 1
        self.info = dict(game_time=100., seq=101, reset_ack_seq=1, last_action_seq=1,
                         reset_ok=True, dt=0., dt_clipped=False, nonfinite_obs_fields=0,
                         fixed=True, escape_count=0, death_count=7, death_delta=0)
        return self.x, self.info

    def step(self, action):
        self.base.client.seq += 1
        self.info.update(game_time=self.info["game_time"] + self.dt, dt=self.dt,
                         seq=self.info["seq"]+1, last_action_seq=self.base.client.seq,
                         move_only=True, effective_roll=0, death_count=7+int(self.dead),
                         death_delta=int(self.dead), displacement=7., reward_effective_dt=.07)
        self.info.update(self.changes)
        return self.x, 123., self.dead, self.trunc, self.info


class TestHorizon(unittest.TestCase):
    def setUp(self):
        self.source = Source()
        self.env = HorizonArena(self.source)

    def test_reset_and_timeout(self):
        with self.assertRaises(gym.error.ResetNeeded):
            self.env.step(1)
        x, _ = self.env.reset()
        np.testing.assert_array_equal(x[:, -1], 1.)
        self.assertEqual(x.shape, (9, 17))
        self.source.dt = .125
        for _ in range(479):
            _, _, done, trunc, _ = self.env.step(1)
            self.assertFalse(done or trunc)
        self.source.trunc = True
        self.source.dt = .15
        x, r, done, trunc, info = self.env.step(1)
        self.assertTrue(done and not trunc)
        self.assertEqual(info["episode_reason"], "timeout")
        self.assertAlmostEqual(r, .0125)
        self.assertAlmostEqual(info["credited_dt"], .125)
        self.assertEqual(info["legacy_reward"], 123.)
        np.testing.assert_array_equal(x[:, -1], 0.)
        with self.assertRaises(gym.error.ResetNeeded):
            self.env.step(1)
        self.assertEqual(self.env.reset()[1]["remaining_s"], 60.)

    def test_death_after_automatic_heal(self):
        self.env.reset()
        self.source.player["hp"] = .5
        x, r, _, _, info = self.env.step(0)
        self.assertAlmostEqual(r, -2.4925)
        self.assertAlmostEqual(x[0, -1], 59.925/60)
        self.source.player["hp"] = 3
        self.source.dead = True
        x, r, done, trunc, info = self.env.step(0)
        self.assertTrue(done and not trunc)
        self.assertEqual(info["episode_reason"], "death")
        self.assertAlmostEqual(r, -3.4925)
        self.assertEqual(info["damage_taken"], .5)
        self.assertEqual(info["displacement"], -1.)
        self.assertNotIn("reward_effective_dt", info)
        self.assertAlmostEqual(info["remaining_s"], 59.85)

    def test_corrupt_frames_abort_episode(self):
        for changes in [dict(last_action_seq=5), dict(seq=104), dict(dt_clipped=True),
                        dict(fixed=False), dict(reset_ack_seq=8), dict(escape_count=1),
                        dict(effective_roll=1), dict(death_count=9), dict(game_time=102)]:
            with self.subTest(changes=changes):
                self.env.reset()
                self.source.changes = changes
                with self.assertRaises(RuntimeError):
                    self.env.step(2)
                with self.assertRaises(gym.error.ResetNeeded):
                    self.env.step(2)

    def test_invalid_reset(self):
        self.source.player["armor"] = 1
        with self.assertRaises(RuntimeError):
            self.env.reset()

    def test_death_on_timeout_is_death(self):
        self.env.reset()
        self.source.dt = .125
        for _ in range(479):
            self.env.step(0)
        self.source.dead = self.source.trunc = True
        x, reward, terminated, truncated, info = self.env.step(0)
        self.assertTrue(terminated and not truncated)
        self.assertEqual(info["episode_reason"], "death")
        self.assertEqual(x[0, -1], 0.)
        self.assertAlmostEqual(reward, .0125 - 6.)

    def test_policy_and_value_receive_clock(self):
        model = frozen(self.env)
        first = model.policy.features_extractor.score[0]
        self.assertEqual(first.in_features, 17)
        self.assertFalse(first.weight.requires_grad)
        self.assertEqual(first.weight[:, -1].count_nonzero(), 0)
        # Modify only this throwaway copy to test both output paths.
        with torch.no_grad():
            first.weight[:, -1] = 1.
            x = torch.zeros(2, 9, 17)
            x[:, 0, 5] = 1.
            x[1, :, -1] = 1.
            logits = model.policy.get_distribution(x).distribution.logits
            values = model.policy.predict_values(x)
        self.assertFalse(torch.allclose(logits[0], logits[1]))
        self.assertFalse(torch.allclose(values[0], values[1]))
