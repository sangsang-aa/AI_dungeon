"""Gymnasium wrapper for the EtgGym TCP MVP.

The C# plugin owns the room, enemies, and soft reset; observations are the
S2 grid/scalars/rays contract. Reward is dt-based since S3-A (ADR-034).
"""

from __future__ import annotations

import math
import time
from typing import Any

import gymnasium as gym
import numpy as np
from gymnasium import spaces

from . import obs as obs_pack
from .ipc import EtgClient

# S3-A / ADR-034 reward constants. One decision is 1/15 game-second, so a
# 200ms cap is 3 missed decisions; anything beyond that is a fault, not a
# survival reward. near-miss is OFF for the S3-A baseline.
DT_CAP = 3.0 / 15.0  # 0.2 s
NEAR_MISS_WEIGHT = 0.0
NEAR_MISS_STEP_CAP = 0.01
REWARD_MIN, REWARD_MAX = -12.0, 2.0
DEATH_PENALTY = 10.0


def compute_dt_reward(
    game_time: float,
    prev_game_time: float,
    hp: float,
    prev_hp: float,
    death_delta: int,
    near_miss: int = 0,
) -> tuple[float, float, bool, float]:
    """Pure reward function (ADR-034 / S3-A).

    Returns ``(reward, dt, dt_clipped, damage)``. ``dt`` is measured in scaled
    game seconds and capped at 200ms; ``dt_clipped`` reports whether the cap
    fired, so acceptance can assert it stayed zero at 15Hz.
    """
    raw_dt = max(0.0, float(game_time) - float(prev_game_time))
    dt_clipped = raw_dt > DT_CAP + 1e-9
    dt = min(raw_dt, DT_CAP)
    damage = max(0.0, float(prev_hp) - float(hp))
    bonus = (
        min(NEAR_MISS_WEIGHT * int(near_miss), NEAR_MISS_STEP_CAP)
        if NEAR_MISS_WEIGHT > 0.0
        else 0.0
    )
    reward = dt - damage - DEATH_PENALTY * int(death_delta) + bonus
    reward = float(np.clip(reward, REWARD_MIN, REWARD_MAX))
    return reward, dt, dt_clipped, damage


class EtgGymEnv(gym.Env):
    """Single-room Enter the Gungeon environment over localhost TCP.

    The game must already be in the fixed 1-1 arena with 3 Bullet Kin before
    ``reset`` is called. ``reset`` invokes the C# ``SoftReset`` path; it never
    uses ``QuickRestart``.
    """

    metadata = {"render_modes": []}

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
        max_episode_seconds: float = 60.0,
        timeout: float = 5.0,
    ) -> None:
        super().__init__()
        self.host = host
        self.port = port
        self.max_episode_seconds = float(max_episode_seconds)
        self.timeout = float(timeout)

        self.client = EtgClient(host, port, timeout=timeout)

        # S2 observation: 7-channel 64x64 grid, 20 normalized scalars, 32 ray values.
        self.observation_space = spaces.Dict(
            {
                "grid": spaces.Box(
                    low=0.0, high=1.0, shape=(7, 64, 64), dtype=np.float32
                ),
                "scalars": spaces.Box(
                    low=-1.0, high=1.0, shape=(20,), dtype=np.float32
                ),
                "rays": spaces.Box(
                    low=-1.0, high=1.0, shape=(32,), dtype=np.float32
                ),
            }
        )
        self.action_space = spaces.MultiDiscrete([9, 16, 2, 2, 2, 2])

        self._start_time = 0.0
        self._prev_hp = 0.0
        self._prev_game_time = 0.0
        self._start_death_count = 0
        self.dt_clipped_steps = 0  # per-episode count; S3-A acceptance requires 0
        self._last_obs: dict[str, Any] | None = None
        # ADR-036: cumulative count of non-finite floats repaired at the IPC
        # boundary. Kept for the whole env lifetime so evidence can assert 0.
        self.nonfinite_obs_fields = 0
        self.nonfinite_obs_fields_step = 0

    def _sanitize_raw(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Replace NaN/Infinity from the C# payload with 0 before any use.

        ADR-036: C# ``F()`` already emits 0.000 at the source, but this is the
        last line of defence for older DLLs / malformed payloads. Sanitizing
        here also keeps UDP and JSONL free of invalid JSON NaN literals.
        """
        count = 0

        def visit(value: Any) -> Any:
            nonlocal count
            if isinstance(value, dict):
                return {key: visit(item) for key, item in value.items()}
            if isinstance(value, list):
                return [visit(item) for item in value]
            if isinstance(value, tuple):
                return tuple(visit(item) for item in value)
            if isinstance(value, (float, np.floating)) and not math.isfinite(float(value)):
                count += 1
                return 0.0
            return value

        clean = visit(raw)
        self.nonfinite_obs_fields_step = count
        self.nonfinite_obs_fields += count
        return clean if isinstance(clean, dict) else raw

    @property
    def last_raw_obs(self) -> dict[str, Any] | None:
        """Last C# v2 observation dict (public, read-only).

        ADR-030: the telemetry wrapper reads through this accessor instead of
        the private ``_last_obs``. Returns None before the first reset/step.
        """
        return self._last_obs

    # ------------------------------------------------------------------
    # Gym API
    # ------------------------------------------------------------------
    def reset(self, *, seed: int | None = None, options: dict | None = None):
        super().reset(seed=seed)
        self._ensure_connected()

        request = self.client.send_action(
            move=0, aim=0, shoot=0, roll=0, reload_=0, interact=0, reset=1
        )
        deadline = time.monotonic() + self.timeout
        raw: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            raw = self._sanitize_raw(self._recv_obs())
            if int(raw.get("reset_ack_seq", -1)) >= int(request["seq"]):
                break

        if raw is None or int(raw.get("reset_ack_seq", -1)) < int(request["seq"]):
            raise RuntimeError("timed out waiting for C# reset acknowledgement")
        if not bool(raw.get("reset_ok", False)):
            raise RuntimeError(
                "C# soft reset failed; ensure the game is in the fixed 1-1 arena "
                "and the plugin has DeathGuard/SoftReset available"
            )

        self._start_time = float(raw.get("time", 0.0))
        self._prev_game_time = self._start_time
        self._prev_hp = float(raw.get("player", {}).get("hp", 0.0))
        self._start_death_count = int((raw.get("events") or {}).get("death_count", 0))
        self.dt_clipped_steps = 0
        self._last_obs = raw
        return self._pack_obs(raw), self._info(
            raw, dt=0.0, dt_clipped=False, death_delta=0, near_miss=0,
            episode_reason="reset", dt_clipped_steps=self.dt_clipped_steps,
            nonfinite_obs_fields=self.nonfinite_obs_fields,
            nonfinite_obs_fields_step=self.nonfinite_obs_fields_step,
        )

    def step(self, action):
        action = np.asarray(action, dtype=np.int64)
        if action.shape != (6,):
            raise ValueError(f"expected 6 action values, got shape {action.shape}")
        if not self.action_space.contains(action):
            raise ValueError(f"action {action.tolist()} is outside {self.action_space}")

        self._ensure_connected()
        request = self.client.send_action(
            move=int(action[0]),
            aim=int(action[1]),
            shoot=int(action[2]),
            roll=int(action[3]),
            reload_=int(action[4]),
            interact=int(action[5]),
        )
        raw = self._sanitize_raw(self._wait_for_action(int(request["seq"])))
        self._last_obs = raw

        obs = self._pack_obs(raw)
        hp = float(raw.get("player", {}).get("hp", 0.0))
        events = raw.get("events") or {}
        death_count = int(events.get("death_count", 0))
        death_delta = max(0, death_count - self._start_death_count)

        # S3-A dt reward (ADR-034): survival scales with scaled GAME time, so
        # 15Hz and 2x timescale both yield ~1.0 reward/second. near_miss=0.
        game_time = float(raw.get("time", 0.0))
        reward, dt, dt_clipped, damage = compute_dt_reward(
            game_time=game_time,
            prev_game_time=self._prev_game_time,
            hp=hp,
            prev_hp=self._prev_hp,
            death_delta=death_delta,
            near_miss=0,
        )
        if dt_clipped:
            self.dt_clipped_steps += 1
        self._prev_hp = hp
        self._prev_game_time = game_time

        terminated = bool(death_delta > 0)
        truncated = bool(
            self.max_episode_seconds > 0.0
            and game_time - self._start_time >= self.max_episode_seconds
        )
        reason = "death" if terminated else ("timeout" if truncated else "running")
        return obs, float(reward), terminated, truncated, self._info(
            raw,
            dt=dt,
            dt_clipped=dt_clipped,
            death_delta=death_delta,
            near_miss=0,
            damage_taken=damage,
            episode_reason=reason,
            dt_clipped_steps=self.dt_clipped_steps,
            nonfinite_obs_fields=self.nonfinite_obs_fields,
            nonfinite_obs_fields_step=self.nonfinite_obs_fields_step,
        )

    def render(self):
        return None

    def close(self):
        self.client.close()

    # ------------------------------------------------------------------
    # TCP helpers
    # ------------------------------------------------------------------
    def _ensure_connected(self) -> None:
        if self.client.sock is None:
            self.client.connect()

    def _recv_obs(self) -> dict[str, Any]:
        try:
            return self.client.recv_obs()
        except (ConnectionError, OSError) as exc:
            raise RuntimeError(f"TCP observation failed: {exc}") from exc

    def _wait_for_action(self, seq: int) -> dict[str, Any]:
        deadline = time.monotonic() + self.timeout
        last: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            raw = self._recv_obs()
            last = raw
            if int(raw.get("last_action_seq", -1)) >= int(seq):
                return raw
        raise RuntimeError(
            f"timed out waiting for action seq={seq}; last obs={None if last is None else last.get('last_action_seq')}"
        )

    # ------------------------------------------------------------------
    # Observation conversion
    # ------------------------------------------------------------------
    @staticmethod
    def _pack_obs(raw: dict[str, Any]) -> dict[str, np.ndarray]:
        return obs_pack.pack_obs(raw)

    @staticmethod
    def _info(
        raw: dict[str, Any],
        dt: float = 0.0,
        dt_clipped: bool = False,
        death_delta: int = 0,
        near_miss: int = 0,
        damage_taken: float = 0.0,
        episode_reason: str = "running",
        dt_clipped_steps: int = 0,
        nonfinite_obs_fields: int = 0,
        nonfinite_obs_fields_step: int = 0,
    ) -> dict[str, Any]:
        # ADR-051: additive arena-membership evidence. `fixed`/`escape_count`
        # are optional C# fields (schema stays version=2). When absent we mark
        # escape_source="unavailable" so eval cannot pass on an old DLL.
        room = raw.get("room") or {}
        has_fixed = "fixed" in room
        has_escape = "escape_count" in room
        if has_fixed and has_escape:
            escape_source = "additive"
            arena_fixed = bool(room.get("fixed", False))
            arena_escape_count = int(room.get("escape_count", 0))
        else:
            escape_source = "unavailable"
            arena_fixed = bool(room.get("fixed", False)) if has_fixed else False
            arena_escape_count = -1  # sentinel: not reported by this DLL
        return {
            "seq": int(raw.get("seq", -1)),
            "game_time": float(raw.get("time", 0.0)),
            "last_action_seq": int(raw.get("last_action_seq", -1)),
            "reset_ack_seq": int(raw.get("reset_ack_seq", -1)),
            "reset_ok": bool(raw.get("reset_ok", False)),
            "death_count": int((raw.get("events") or {}).get("death_count", 0)),
            "death_delta": int(death_delta),
            "dt": float(dt),
            "dt_clipped": bool(dt_clipped),
            "dt_clipped_steps": int(dt_clipped_steps),
            "near_miss": int(near_miss),
            "damage_taken": float(damage_taken),
            "episode_reason": episode_reason,
            "nonfinite_obs_fields": int(nonfinite_obs_fields),
            "nonfinite_obs_fields_step": int(nonfinite_obs_fields_step),
            # ADR-051 additive fields (not part of obs space):
            "fixed": arena_fixed,
            "escape_count": arena_escape_count,
            "escape_source": escape_source,
        }
