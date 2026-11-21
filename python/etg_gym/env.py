"""Gymnasium wrapper for the EtgGym TCP MVP.

This is intentionally the S1-D MVP:
- the C# plugin owns the room, enemies, and soft reset;
- observations are fixed-shape arrays extracted from the current JSON dict;
- rewards and the S2 grid/scalars/rays contract are not implemented yet.
"""

from __future__ import annotations

import time
from typing import Any

import gymnasium as gym
import numpy as np
from gymnasium import spaces

from . import obs as obs_pack
from .ipc import EtgClient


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
        self._start_death_count = 0
        self._last_obs: dict[str, Any] | None = None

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
            raw = self._recv_obs()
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
        self._prev_hp = float(raw.get("player", {}).get("hp", 0.0))
        self._start_death_count = int((raw.get("events") or {}).get("death_count", 0))
        self._last_obs = raw
        return self._pack_obs(raw), self._info(
            raw, death_delta=0, near_miss=0, episode_reason="reset"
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
        raw = self._wait_for_action(int(request["seq"]))
        self._last_obs = raw

        obs = self._pack_obs(raw)
        hp = float(raw.get("player", {}).get("hp", 0.0))
        events = raw.get("events") or {}
        death_count = int(events.get("death_count", 0))
        death_delta = max(0, death_count - self._start_death_count)

        # Reward v1: survival, HP loss, death penalty, small near-miss bonus.
        damage = max(0.0, self._prev_hp - hp)
        near_miss = 0 if damage > 0.0 else obs_pack.near_miss_count(raw)
        reward = 0.067 - 1.0 * damage + min(0.02 * near_miss, 0.2)
        if death_delta > 0:
            reward -= 10.0
        reward = float(np.clip(reward, -12.0, 2.0))
        self._prev_hp = hp

        terminated = bool(death_delta > 0)
        game_time = float(raw.get("time", 0.0))
        truncated = bool(
            self.max_episode_seconds > 0.0
            and game_time - self._start_time >= self.max_episode_seconds
        )
        reason = "death" if terminated else ("timeout" if truncated else "running")
        return obs, float(reward), terminated, truncated, self._info(
            raw,
            death_delta=death_delta,
            near_miss=near_miss,
            damage_taken=damage,
            episode_reason=reason,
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
        death_delta: int = 0,
        near_miss: int = 0,
        damage_taken: float = 0.0,
        episode_reason: str = "running",
    ) -> dict[str, Any]:
        return {
            "seq": int(raw.get("seq", -1)),
            "game_time": float(raw.get("time", 0.0)),
            "last_action_seq": int(raw.get("last_action_seq", -1)),
            "reset_ack_seq": int(raw.get("reset_ack_seq", -1)),
            "reset_ok": bool(raw.get("reset_ok", False)),
            "death_count": int((raw.get("events") or {}).get("death_count", 0)),
            "death_delta": int(death_delta),
            "near_miss": int(near_miss),
            "damage_taken": float(damage_taken),
            "episode_reason": episode_reason,
        }
