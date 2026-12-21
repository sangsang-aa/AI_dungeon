"""Finite-horizon adapter for the strict, move-only ADR-085 Arena."""
import math

import gymnasium as gym
import numpy as np

from .mpc import WIDTH
from .outcome import HORIZON, outcome_step


class HorizonArena(gym.Wrapper):
    """Expose a clock to actor and critic and terminate at the task horizon."""

    def __init__(self, env):
        super().__init__(env)
        if env.observation_space.shape != (9, WIDTH) or env.action_space != gym.spaces.Discrete(9):
            raise ValueError("Expected nine predictive movement candidates")
        low = np.column_stack((env.observation_space.low, np.zeros(9, dtype=np.float32)))
        high = np.column_stack((env.observation_space.high, np.ones(9, dtype=np.float32)))
        self.observation_space = gym.spaces.Box(low, high, dtype=np.float32)
        self.active = False

    def _player(self, info):
        base = self.env.base
        raw = base.last_raw_obs
        player = raw["player"]
        if (not base.strict_arena_reset or not info["fixed"] or info["escape_count"]
                or info["dt_clipped"] or info["nonfinite_obs_fields"]
                or info["last_action_seq"] != base.client.seq
                or player["armor"] != 0 or player["max_hp"] != 3 or player["rolling"]
                or not math.isfinite(info["game_time"])):
            raise RuntimeError(f"Invalid arena frame: requested={base.client.seq}, "
                               f"player={player}, info={info}")
        return player

    def _observe(self, x, info, remaining):
        y = np.column_stack((x, np.full(9, remaining / HORIZON, dtype=np.float32)))
        if not self.observation_space.contains(y):
            raise RuntimeError("Observation outside the candidate space")
        info["remaining_s"] = remaining
        self.seq = info["seq"]
        self.time = info["game_time"]
        return y

    def reset(self, **kwargs):
        self.active = False
        x, raw_info = self.env.reset(**kwargs)
        info = dict(raw_info)
        player = self._player(info)
        if (not info["reset_ok"] or info["reset_ack_seq"] != info["last_action_seq"]
                or info["dt"] or player["hp"] != 3 or player["invuln"]):
            raise RuntimeError("Missing clean reset ACK")
        self.hp = player["hp"]
        self.origin = info["game_time"]
        self.deaths = info["death_count"]
        self.ack = info["reset_ack_seq"]
        obs = self._observe(x, info, HORIZON)
        self.active = True
        return obs, info

    def step(self, action):
        if not self.active:
            raise gym.error.ResetNeeded("HorizonArena requires a successful reset")
        if not self.action_space.contains(action):
            raise ValueError("Invalid movement")
        # A failed transition also requires a new reset, never reuse stale state.
        self.active = False
        x, legacy, dead, truncated, raw_info = self.env.step(action)
        info = dict(raw_info)
        player = self._player(info)
        if (info["seq"] != self.seq + 1 or info["reset_ack_seq"] != self.ack
                or info["death_count"] - self.deaths != int(dead)
                or info["death_delta"] != int(dead) or not info["move_only"]
                or info["effective_roll"] or not math.isclose(
                    info["dt"], info["game_time"] - self.time, rel_tol=0, abs_tol=1e-9)):
            raise RuntimeError(f"Inconsistent transition after seq={self.seq}, "
                               f"time={self.time}, deaths={self.deaths}: {info}")
        result = outcome_step(self.time - self.origin, info["dt"], self.hp, player["hp"], dead)
        if truncated and not result.terminal:
            raise RuntimeError("Unexpected truncation before task horizon")
        elapsed = info["game_time"] - self.origin
        remaining = max(0., HORIZON - elapsed)
        if result.terminal and not dead:
            remaining = 0.
        # Keep old displacement shaping out of the active reward diagnostics.
        for key in ("move_factor", "reward_effective_dt", "net_disp_8", "window_factor",
                    "coherence_8", "coherence_factor"):
            info.pop(key, None)
        info.update(legacy_reward=legacy, damage_taken=result.loss, credited_dt=result.seconds,
                    episode_reason="death" if dead else "timeout" if result.terminal else "running")
        if dead:
            info["displacement"] = -1.  # Death guard may have teleported the player.
        obs = self._observe(x, info, remaining)
        self.hp = player["hp"]
        self.active = not result.terminal
        return obs, result.reward, result.terminal, False, info
