"""Self-contained fixed-room roll arena (ADR-143): one class, no wrapper tower.

Replaces TemporalArena(HorizonArena(RollArena -> DemoAActionWrapper -> EtgGymEnv))
while preserving exact observation layout (9, 68), controller lock state, reward
accounting and assertion messages. Only etg_gym internal modules are imported.
"""
from __future__ import annotations

from collections import deque
import json
import math
from time import perf_counter_ns

import gymnasium as gym
import numpy as np

from .dodge import BONUS, MAX_PAID, DodgeTracker
from .env import (BULLET_KIN_ROSTER, EtgGymEnv, MIXED_ROSTER, RED_SHOTGUN_ROSTER,
                  TWO_RED_ROSTER)
from .ipc import EtgClient
from .mpc import features, validate_walk_bounds
from .outcome import HORIZON, outcome_step
from .roll_guide import bullet_roll_features, cross_potential_factor, full_roll_features
from .roll_prediction import roll_features
from .temporal import LAGS
from .wrappers import DemoAActionWrapper

ROSTERS = (BULLET_KIN_ROSTER, RED_SHOTGUN_ROSTER, MIXED_ROSTER, TWO_RED_ROSTER)


def roster_guids(roster: int | None) -> tuple[str, ...] | None:
    return ROSTERS[roster] if roster is not None else None


class TraceClient:
    """Transparent tap on a live EtgClient recording TCP exchange (never alters ACK)."""

    def __init__(self, client):
        self.client = client
        self.events = []
        self.last_read = None
        self.last_seq = None
        self.resetting = True

    def __getattr__(self, key):
        return getattr(self.client, key)

    def send_action(self, **kwargs):
        start = perf_counter_ns()
        request = self.client.send_action(**kwargs)
        end = perf_counter_ns()
        self.resetting = bool(request["reset"])
        self.events.append(dict(kind="send", at_ns=start, request=request,
                                send_ms=(end - start) / 1e6,
                                since_read_ms=None if self.last_read is None
                                else (start - self.last_read) / 1e6))
        return request

    def recv_obs(self):
        try:
            raw = self.client.recv_obs()
        except Exception as exc:
            self.events.append(dict(kind="read_error", at_ns=perf_counter_ns(), error=repr(exc)))
            raise
        self.last_read = perf_counter_ns()
        seq, ack = raw["seq"], raw["last_action_seq"]
        status = ("reset" if self.resetting else "old" if ack < self.seq else
                  "future" if ack > self.seq else "match")
        gap = self.last_seq is not None and seq != self.last_seq + 1
        self.events.append(dict(kind="recv", at_ns=self.last_read, requested=self.seq,
                                status=status, gap=gap, raw=raw))
        self.last_seq = seq
        return raw

    def save(self, path):
        with path.open("x", encoding="utf8") as f:
            for event in self.events:
                f.write(json.dumps(event, ensure_ascii=False) + "\n")
        self.events.clear()

    def close(self):
        close = getattr(self.client, "close", None)
        if callable(close):
            close()


class Wire:
    """Replay the entire TCP exchange including any out-of-episode reset wait."""

    def __init__(self, events):
        self.events = iter(events)
        self.sock = self
        self.seq = 0
        self.last = None
        self.resetting = False

    def send_action(self, **action):
        event = next(self.events)
        self.seq += 1
        self.resetting = bool(action.get("reset"))
        expected = dict(seq=self.seq, reset=int(self.resetting), move=int(action["move"]),
                        roll=int(action["roll"]), aim=0, shoot=0, reload=0, interact=0)
        if action.get("red_shotgun") is not None:
            expected["red_shotgun"] = int(action["red_shotgun"])
        if action.get("shot_velocity"):
            if not self.resetting or action["shot_velocity"] != 1:
                raise ValueError("Invalid shot_velocity request")
            expected["shot_velocity"] = 1
        if any(action.get(k) for k in ("aim", "shoot", "reload_", "interact", "human", "takeover")):
            raise ValueError("Unexpected non-Demo-A command")
        recorded = event["request"].copy()
        recorded.pop("client_time")
        if event["kind"] != "send" or recorded != expected:
            raise ValueError(f"Command mismatch at {self.seq}")
        return expected

    def recv_obs(self):
        e = next(self.events)
        if e["kind"] == "read_error" and e["error"] == "TimeoutError('timed out')":
            raise TimeoutError("timed out")
        if e["kind"] != "recv":
            raise ValueError("Expected a TCP observation")
        raw = e["raw"]
        if (e["requested"] != self.seq or
                e["status"] != ("reset" if self.resetting else "match") or
                (not self.resetting and (e["gap"] or raw["seq"] != self.last + 1
                                        or raw["last_action_seq"] != self.seq))):
            raise ValueError(f"Invalid receipt at {self.seq}")
        self.last = raw["seq"]
        return raw

    def finish(self):
        if next(self.events, None) is not None:
            raise ValueError("Unconsumed TCP events")

    def close(self):
        pass


class FixedRoomRollEnv(gym.Env):
    """Fixed 20x20 room arena with directed rolls, survival reward and obs history."""

    metadata = {"render_modes": []}

    def __init__(self, client=None, *, bonus=False, directed=True, landing=True,
                 roster=3, horizon=HORIZON, attempt_bonus=0.0,
                 effective_bonus=BONUS, effective_max_paid=MAX_PAID,
                 native_only_bonus=False, bullet_geometry=False,
                 wall_pin_rate=0.0, idle_roll_penalty=0.0, idle_roll_max_count=200,
                 cross_potential_bonus=0.0, cross_potential_max_paid=10,
                 independent_settlement=False, shot_velocity=0, walk_bounds=0, roll_window=0):
        super().__init__()
        validate_walk_bounds(walk_bounds)
        self.walk_bounds = walk_bounds
        if type(roll_window) is not int or roll_window not in (0, 1):
            raise ValueError("roll_window must be 0 (legacy) or 1 (full path)")
        if roll_window and not bullet_geometry:
            raise ValueError("roll_window=1 requires bullet_geometry=True")
        self.roll_window = roll_window
        if not (0 < horizon <= 3600.):
            raise ValueError("Invalid task horizon")
        for v in (wall_pin_rate, idle_roll_penalty):
            if type(v) not in (int, float) or not math.isfinite(v) or v < 0.0:
                raise ValueError("Invalid roll shaping penalty parameter")
        if (type(cross_potential_bonus) not in (int, float)
                or not math.isfinite(cross_potential_bonus)
                or not 0.0 <= cross_potential_bonus <= 1.0):
            raise ValueError("Invalid cross_potential_bonus")
        if type(cross_potential_max_paid) is not int or cross_potential_max_paid < 1:
            raise ValueError("Invalid cross_potential_max_paid")
        if type(idle_roll_max_count) is not int or idle_roll_max_count < 0:
            raise ValueError("Invalid idle_roll_max_count")
        if type(attempt_bonus) not in (int, float) or not math.isfinite(attempt_bonus) \
                or not 0. <= attempt_bonus <= .1:
            raise ValueError("Invalid attempt bonus")
        if (type(effective_bonus) not in (int, float) or not math.isfinite(effective_bonus)
                or not 0. <= effective_bonus <= 1.0):
            raise ValueError("Invalid effective bonus")
        if effective_max_paid is not None and (type(effective_max_paid) is not int
                                              or effective_max_paid < 1):
            raise ValueError("Invalid effective_max_paid")
        if native_only_bonus and attempt_bonus:
            raise ValueError("native_only_bonus requires attempt_bonus == 0")
        if not directed or not landing:
            raise ValueError("FixedRoomRollEnv requires directed=True and landing=True")

        self.horizon = float(horizon)
        self.bonus = bool(bonus)
        self.directed = bool(directed)
        self.attempt_bonus = float(attempt_bonus)
        self.effective_bonus = float(effective_bonus)
        self.effective_max_paid = effective_max_paid
        self.native_only_bonus = bool(native_only_bonus)
        self.independent_settlement = independent_settlement
        self.bullet_geometry = bool(bullet_geometry)
        self.wall_pin_rate = float(wall_pin_rate)
        self.idle_roll_penalty = float(idle_roll_penalty)
        self.idle_roll_max_count = int(idle_roll_max_count)
        self.cross_potential_bonus = float(cross_potential_bonus)
        self.cross_potential_max_paid = int(cross_potential_max_paid)

        if roster is not None:
            if isinstance(roster, bool) or roster not in (0, 1, 2, 3):
                raise ValueError("roster must be 0, 1, 2, 3 or None")
            expected = ROSTERS[roster]
            reset_flag = int(roster)
        else:
            expected, reset_flag = None, None
        self.roster = roster
        self.expected_enemy_guids = expected

        self.base = EtgGymEnv(strict_arena_reset=True, expected_enemy_guids=expected,
                              shot_velocity=shot_velocity,
                              reset_red_shotgun=reset_flag,
                              max_episode_seconds=self.horizon)
        original_client = self.base.client
        chosen = TraceClient(EtgClient()) if client is None else client
        self.base.client = chosen
        if original_client is not chosen:
            try:
                original_client.close()
            except Exception:
                pass
        self.game = DemoAActionWrapper(self.base, move_only=False, roll_enabled=True,
                                       directed_only=directed)
        self.action_space = self.game.action_space

        # Build exact (9, 68) observation box matching TemporalArena(HorizonArena(...)).
        low16 = np.full((9, 16), -2.0, dtype=np.float32)
        high16 = np.full((9, 16), 2.0, dtype=np.float32)
        span = high16 - low16
        lows = [low16, -span, -span, -span, np.zeros((9, 1), np.float32),
                np.zeros((9, 3), np.float32)]
        highs = [high16, span, span, span, np.ones((9, 1), np.float32),
                 np.full((9, 3), 4.0, np.float32)]
        if bullet_geometry:
            lows.append(np.zeros((9, 3), np.float32))
            highs.append(np.ones((9, 3), np.float32))
        self.observation_space = gym.spaces.Box(np.column_stack(lows),
                                                np.column_stack(highs), dtype=np.float32)
        self.history = deque(maxlen=max(LAGS))
        self.active = False
        self.lock = 0
        self.button = 0
        self.age = 0.0
        self.previous = 0
        self.origin_native = True
        self._roll_native = True
        self._idle_pen_count = 0
        self._cp_paid_count = 0
        self.native_effective = 0

    @property
    def last_raw(self) -> dict:
        return self.base.last_raw_obs

    def _player(self, info):
        base = self.base
        raw = base.last_raw_obs
        player = raw["player"]
        if (not base.strict_arena_reset or not info["fixed"] or info["escape_count"]
                or info["dt_clipped"] or info["nonfinite_obs_fields"]
                or info["last_action_seq"] != base.client.seq
                or player["armor"] != 0 or player["max_hp"] != 3
                or not math.isfinite(info["game_time"])):
            raise RuntimeError(f"Invalid arena frame: requested={base.client.seq}, "
                               f"player={player}, info={info}")
        return player

    def _feat16(self):
        raw = self.last_raw
        if raw["room"].get("escape_count") != 0 or self.base.nonfinite_obs_fields:
            raise ValueError("Invalid game state")
        return features(raw, self.previous, self.age, predictive=True, walk_bounds=self.walk_bounds)

    def _observe(self, x16, info, remaining):
        y = np.column_stack((x16, np.full(9, remaining / self.horizon, dtype=np.float32)))
        # Validate 17-col intermediate against the legacy HorizonArena space bounds.
        if not (np.all(y >= -2.0) and np.all(y[:, :16] <= 2.0)
                and np.all((y[:, -1] >= 0.0) & (y[:, -1] <= 1.0))):
            raise RuntimeError("Observation outside the candidate space")
        info["remaining_s"] = remaining
        if self.walk_bounds:
            info["walk_bounds"] = self.walk_bounds
        self.seq = info["seq"]
        self.time = info["game_time"]
        current = y[:, :16]
        if not self.history:
            self.history.extend([current.copy()] * self.history.maxlen)
        result = np.column_stack(
            [current, *(current - self.history[-i] for i in LAGS), y[:, -1]])
        self.history.append(current.copy())
        result = np.column_stack((result, roll_features(self.last_raw)))
        if self.roll_window:
            geometry, transition = full_roll_features(self.last_raw)
            info["roll_window"] = self.roll_window
            info["roll_transition"] = transition.tolist()
            result = np.column_stack((result, geometry))
        elif self.bullet_geometry:
            result = np.column_stack((result, bullet_roll_features(self.last_raw)))
        if not self.observation_space.contains(result):
            raise RuntimeError("Invalid temporal observation")
        return result

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        self.active = False
        _, raw_info = self.game.reset()
        info = dict(raw_info)
        self.previous, self.age = 0, 0.0
        x16 = self._feat16()
        player = self._player(info)
        if (not info["reset_ok"] or info["reset_ack_seq"] != info["last_action_seq"]
                or info["dt"] or player["hp"] != 3 or player["invuln"] or player["rolling"]):
            raise RuntimeError("Missing clean reset ACK")
        self.dodge = DodgeTracker(self.last_raw, attempt_bonus=self.attempt_bonus,
                                  effective_bonus=self.effective_bonus,
                                  effective_max_paid=self.effective_max_paid,
                                  independent_settlement=self.independent_settlement,
                                  native_only_bonus=self.native_only_bonus)
        self.button = self.lock = 0
        self.hp = player["hp"]
        self.origin = info["game_time"]
        self.deaths = info["death_count"]
        self.ack = info["reset_ack_seq"]
        self.history.clear()
        self.origin_native = True
        self._roll_native = True
        self._idle_pen_count = 0
        self._cp_paid_count = 0
        self.native_effective = 0
        obs = self._observe(x16, info, self.horizon)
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
        self.active = False
        _, legacy, dead, truncated, raw_info = self.game.step(action)
        info = dict(raw_info)
        sent_move = info["effective_move"]
        self.age = (self.age if sent_move == self.previous else 0.) + info["dt"]
        self.previous = sent_move
        x16 = self._feat16()
        player = self._player(info)
        if (info["seq"] != self.seq + 1 or info["reset_ack_seq"] != self.ack
                or info["death_count"] - self.deaths != int(dead)
                or info["death_delta"] != int(dead) or info["move_only"] != False
                or info["effective_roll"] != (action[1] if self.directed else 0)
                or not math.isclose(info["dt"], info["game_time"] - self.time,
                                    rel_tol=0, abs_tol=1e-9)):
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
        for key in ("move_factor", "reward_effective_dt", "net_disp_8", "window_factor",
                    "coherence_8", "coherence_factor"):
            info.pop(key, None)
        info.update(legacy_reward=legacy, damage_taken=result.loss, credited_dt=result.seconds,
                    episode_reason="death" if dead else "timeout" if result.terminal else "running")
        if dead:
            info["displacement"] = -1.
        raw = self.last_raw
        move, button = map(int, action)
        sent = info["effective_move"]
        previous_id = self.dodge.event["id"]
        dodge = self.dodge.step(raw, result, native=self.origin_native)
        started = self.dodge.event["id"] == previous_id + 1
        if self.directed and (started != bool(button) or sent != move
                              or type(player["rolling"]) is not bool):
            raise RuntimeError("Directed roll command and game confirmation disagree")
        if (info["roll_disabled"] or info["requested_roll"] != button
                or info["roll_direction_locked"] != bool(self.lock)
                or (self.lock and sent != self.lock)
                or (not self.lock and (move or not button) and sent != move)
                or (button and sent not in range(1, 9))
                or (started and (self.button or not button))
                or (player["rolling"] and not (started or self.lock))):
            raise RuntimeError("Invalid roll direction, latch or start event")
        self.button, self.lock = button, sent if player["rolling"] else 0
        if started:
            self._roll_native = bool(self.origin_native)
            self.origin_native = True  # consumed for this roll start
        self.native_effective += sum(s.native for s in dodge.settlements)
        paid_credit = float(dodge.candidate_bonus)
        if self.independent_settlement:
            info["roll_settlements"] = [
                dict(roll_id=s.roll_id, native=s.native, credit=s.credit)
                for s in dodge.settlements]
        if self.wall_pin_rate > 0.0 or self.idle_roll_penalty > 0.0:
            wall_pen = idle_pen = 0.0
            if self.bonus:
                disp = info["displacement"]
                rp = raw["player"]
                bx, by = raw["room"]["base_x"], raw["room"]["base_y"]
                if (info["episode_reason"] != "death" and disp >= 0
                        and min(rp["x"] - bx, rp["y"] - by,
                                20 - (rp["x"] - bx), 20 - (rp["y"] - by)) < 2.2
                        and disp < 0.05):
                    wall_pen = self.wall_pin_rate * float(info["credited_dt"])
                ev = raw.get("events", {}).get("roll") or {}
                if (started and ev.get("vulnerable") is True and ev.get("threats", 0) == 0
                        and self._idle_pen_count < self.idle_roll_max_count):
                    idle_pen = self.idle_roll_penalty
                    self._idle_pen_count += 1
            reward = result.reward + (paid_credit if self.bonus else 0.0) - (wall_pen + idle_pen)
            info.update(wall_pin_penalty=wall_pen, idle_roll_penalty=idle_pen)
        else:
            reward = result.reward + (paid_credit if self.bonus else 0.0)
        if self.cross_potential_bonus > 0.0:
            cp_bonus = 0.0
            if (self.bonus and started and self._roll_native
                    and self._cp_paid_count < self.cross_potential_max_paid):
                ev = raw.get("events", {}).get("roll") or {}
                if ev.get("vulnerable") is True and ev.get("threats", 0) > 0 and sent in range(1, 9):
                    cand_cp = self.cross_potential_bonus * cross_potential_factor(raw, int(sent))
                    if cand_cp > 1e-6:
                        cp_bonus = cand_cp
                        self._cp_paid_count += 1
            reward = reward + cp_bonus
            info["cross_potential_bonus"] = float(cp_bonus)
        info.update(roll_started=started, effective_dodge=dodge.effective,
                    survival_reward=result.reward, candidate_bonus=paid_credit,
                    applied_bonus=paid_credit if self.bonus else 0.)
        obs = self._observe(x16, info, remaining)
        self.hp = player["hp"]
        self.active = not result.terminal
        return obs, reward, result.terminal, False, info

    def action_6d(self, action):
        """Dry-run 6D command conversion used by rejection replay (matches wrapper)."""
        return self.game.action(action)

    def close(self):
        self.game.close()


def make_roll_env(client=None, *, bonus=False, directed=True, landing=True, roster=3,
                  horizon=180.0, attempt_bonus=0.0, effective_bonus=BONUS,
                  effective_max_paid=MAX_PAID, native_only_bonus=False,
                  bullet_geometry=False, wall_pin_rate=0.0, idle_roll_penalty=0.0,
                  idle_roll_max_count=200, cross_potential_bonus=0.0,
                  cross_potential_max_paid=10, independent_settlement=False,
                  shot_velocity=0, walk_bounds=0, roll_window=0) -> FixedRoomRollEnv:
    return FixedRoomRollEnv(client, bonus=bonus, directed=directed, landing=landing,
                            roster=roster, horizon=horizon, attempt_bonus=attempt_bonus,
                            effective_bonus=effective_bonus,
                            effective_max_paid=effective_max_paid,
                            native_only_bonus=native_only_bonus,
                            bullet_geometry=bullet_geometry, wall_pin_rate=wall_pin_rate,
                            idle_roll_penalty=idle_roll_penalty,
                            idle_roll_max_count=idle_roll_max_count,
                            cross_potential_bonus=cross_potential_bonus,
                            cross_potential_max_paid=cross_potential_max_paid,
                            independent_settlement=independent_settlement, shot_velocity=shot_velocity,
                            walk_bounds=walk_bounds, roll_window=roll_window)
