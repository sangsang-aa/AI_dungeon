"""Finite-horizon adapter for the strict fixed arena."""
import math

import gymnasium as gym
import numpy as np

from .dodge import BONUS, MAX_PAID, DodgeTracker
from .mpc import WIDTH
from .outcome import HORIZON, outcome_step


class HorizonArena(gym.Wrapper):
    """Expose a clock to actor and critic and terminate at the task horizon."""

    def __init__(self, env, *, rolls=False, bonus=False, horizon=HORIZON, attempt_bonus=0.,
                 effective_bonus=BONUS, effective_max_paid=MAX_PAID):
        super().__init__(env)
        if not (0 < horizon <= 3600.):
            raise ValueError("Invalid task horizon")
        if type(attempt_bonus) not in (int, float) or not math.isfinite(attempt_bonus) \
                or not 0. <= attempt_bonus <= .1:
            raise ValueError("Invalid attempt bonus")
        if (type(effective_bonus) not in (int, float) or not math.isfinite(effective_bonus)
                or not 0. <= effective_bonus <= 1.0):
            raise ValueError("Invalid effective bonus")
        if effective_max_paid is not None and (type(effective_max_paid) is not int
                                              or effective_max_paid < 1):
            raise ValueError("Invalid effective_max_paid")
        self.horizon = float(horizon)
        self.rolls, self.bonus = rolls, bonus
        self.attempt_bonus = float(attempt_bonus)
        self.effective_bonus = float(effective_bonus)
        self.effective_max_paid = effective_max_paid
        self.directed = rolls and getattr(env.game, "directed_only", False)
        expected = gym.spaces.MultiDiscrete([9, 2]) if rolls else gym.spaces.Discrete(9)
        if bonus and not rolls:
            raise ValueError("Dodge credit requires roll evidence")
        if env.observation_space.shape != (9, WIDTH) or env.action_space != expected:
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
                or player["armor"] != 0 or player["max_hp"] != 3 or (not self.rolls and player["rolling"])
                or not math.isfinite(info["game_time"])):
            raise RuntimeError(f"Invalid arena frame: requested={base.client.seq}, "
                               f"player={player}, info={info}")
        return player

    def _observe(self, x, info, remaining):
        y = np.column_stack((x, np.full(9, remaining / self.horizon, dtype=np.float32)))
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
                or info["dt"] or player["hp"] != 3 or player["invuln"] or player["rolling"]):
            raise RuntimeError("Missing clean reset ACK")
        if self.rolls:
            self.dodge = DodgeTracker(self.env.base.last_raw_obs, attempt_bonus=self.attempt_bonus,
                                      effective_bonus=self.effective_bonus,
                                      effective_max_paid=self.effective_max_paid)
            self.button = self.lock = 0
        self.hp = player["hp"]
        self.origin = info["game_time"]
        self.deaths = info["death_count"]
        self.ack = info["reset_ack_seq"]
        obs = self._observe(x, info, self.horizon)
        self.active = True
        return obs, info

    def step(self, action):
        if not self.active:
            raise gym.error.ResetNeeded("HorizonArena requires a successful reset")
        if not self.action_space.contains(action):
            raise ValueError("Invalid movement")
        if self.directed:
            move, button = action
            if (button and (not move or self.button)
                    or self.lock and (move != self.lock or button)):
                raise ValueError("Invalid command before directed roll step")
        # A failed transition also requires a new reset, never reuse stale state.
        self.active = False
        x, legacy, dead, truncated, raw_info = self.env.step(action)
        info = dict(raw_info)
        player = self._player(info)
        if (info["seq"] != self.seq + 1 or info["reset_ack_seq"] != self.ack
                or info["death_count"] - self.deaths != int(dead)
                or info["death_delta"] != int(dead) or info["move_only"] != (not self.rolls)
                or info["effective_roll"] != (action[1] if self.rolls else 0) or not math.isclose(
                    info["dt"], info["game_time"] - self.time, rel_tol=0, abs_tol=1e-9)):
            raise RuntimeError(f"Inconsistent transition after seq={self.seq}, "
                               f"time={self.time}, deaths={self.deaths}: {info}")
        result = outcome_step(self.time - self.origin, info["dt"], self.hp, player["hp"], dead,
                              horizon=self.horizon)
        if truncated and not result.terminal:
            raise RuntimeError("Unexpected truncation before task horizon")
        elapsed = info["game_time"] - self.origin
        remaining = max(0., self.horizon - elapsed)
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
        reward = result.reward
        if self.rolls:
            raw = self.env.base.last_raw_obs
            move, button = map(int, action)
            sent = info["effective_move"]
            previous_id = self.dodge.event["id"]
            dodge = self.dodge.step(raw, result)
            started = self.dodge.event["id"] == previous_id + 1
            if self.directed and (started != bool(button) or sent != move
                                  or type(player["rolling"]) is not bool):
                raise RuntimeError("Directed roll command and game confirmation disagree")
            if (info["roll_disabled"] or info["requested_roll"] != button
                    or info["roll_direction_locked"] != bool(self.lock)
                    or (self.lock and sent != self.lock)
                    or (not self.lock and (move or not button) and sent != move)
                    or (button and sent not in range(1, 9))
                    # Landing and a successful new press can share a 15 Hz interval.
                    # The previous direction still applies to that wire command.
                    or (started and (self.button or not button))
                    or (player["rolling"] and not (started or self.lock))):
                raise RuntimeError("Invalid roll direction, latch or start event")
            self.button, self.lock = button, sent if player["rolling"] else 0
            reward = dodge.training_reward(result, enabled=self.bonus)
            info.update(roll_started=started, effective_dodge=dodge.effective,
                        survival_reward=result.reward, candidate_bonus=dodge.candidate_bonus,
                        applied_bonus=dodge.candidate_bonus if self.bonus else 0.)
        obs = self._observe(x, info, remaining)
        self.hp = player["hp"]
        self.active = not result.terminal
        return obs, reward, result.terminal, False, info
