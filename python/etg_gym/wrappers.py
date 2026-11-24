"""ADR-030 integration wrappers.

``TelemetryWrapper`` is the single point where an ``EtgGymEnv`` (or any env
exposing ``last_raw_obs``) is wired to telemetry + recording. It is a plain
``gym.Wrapper``: it observes reset/step, emits UDP events and JSONL lines, and
otherwise passes everything through untouched.

Design rules:
- Fire-and-forget preserved: ``Telemetry`` / ``SessionRecorder`` are the
  optional sinks; disabled sinks are zero-cost no-ops and never raise.
- Action-transparent (P1.5): the wrapper records whatever action it receives
  and forwards the identical action to the inner env. Mapping 2D -> 6D is
  ``DemoAActionWrapper``'s job, stacked *inside* this wrapper (S3-A):
      TelemetryWrapper(DemoAActionWrapper(EtgGymEnv))
  so this layer sees the 2D action the policy actually produced.
- Episode numbering lives here: ``episode`` starts at 0 and increments on each
  ``reset()``; the first reset after construction is episode 1.
"""

from __future__ import annotations

from typing import Any

import gymnasium as gym
import numpy as np
from gymnasium import spaces

from .recorder import SessionRecorder
from .telemetry import Telemetry


class DemoAActionWrapper(gym.ActionWrapper):
    """S3-A 2D action space ``[move, roll]`` -> the 6D C# control vector.

    ``move`` indexes ``Dir8`` (0 = none, 3 = right); ``roll`` is a latch trigger.
    When rolling with no movement the C# side would fall back to ``aim``; we set
    ``move=3`` so the roll goes right and keep ``aim=0`` (``Dir16(3)`` is 67.5°,
    not right — S3 review B8). Shoot/reload/interact are always 0 in Demo A.
    """

    ROLL_FALLBACK_MOVE = 3  # Dir8 "right"

    def __init__(self, env: gym.Env) -> None:
        super().__init__(env)
        self.action_space = spaces.MultiDiscrete([9, 2])

    def action(self, act: Any) -> np.ndarray:
        a = np.asarray(act, dtype=np.int64).reshape(-1)
        if a.shape != (2,) or not self.action_space.contains(a):
            raise ValueError(f"expected 2D action in MultiDiscrete([9,2]), got {a.tolist()}")
        move, roll = int(a[0]), int(a[1])
        if roll != 0 and move == 0:
            move = self.ROLL_FALLBACK_MOVE
        return np.array([move, 0, 0, roll, 0, 0], dtype=np.int64)

    @property
    def last_raw_obs(self) -> dict[str, Any] | None:
        """Explicit forward: gymnasium.Wrapper does NOT proxy custom attrs."""
        inner = getattr(self.env, "last_raw_obs", None)
        return inner if isinstance(inner, dict) else None


class TelemetryWrapper(gym.Wrapper):
    """Emit reset/step telemetry + recording around an env with raw obs access.

    Parameters
    ----------
    env:
        A Gymnasium env (typically ``EtgGymEnv``) exposing ``last_raw_obs``.
    telemetry:
        Optional ``Telemetry`` sink. Disabled by default (no-op).
    recorder:
        Optional ``SessionRecorder`` sink. Disabled by default (no-op).
    """

    def __init__(
        self,
        env: gym.Env,
        telemetry: Telemetry | None = None,
        recorder: SessionRecorder | None = None,
    ) -> None:
        super().__init__(env)
        self.telemetry = telemetry if telemetry is not None else Telemetry(enabled=False)
        self.recorder = recorder if recorder is not None else SessionRecorder(enabled=False)
        self.episode = 0

    # -- raw obs access -------------------------------------------------
    @property
    def last_raw_obs(self) -> dict[str, Any] | None:
        """Find raw obs anywhere in the wrapper chain.

        gymnasium.Wrapper does not proxy arbitrary attributes, so a middle
        wrapper (e.g. S3-A's DemoAActionWrapper) must be traversed explicitly
        or telemetry/recorder would silently emit nothing.
        """
        node = self.env
        seen: set[int] = set()
        while node is not None and id(node) not in seen:
            seen.add(id(node))
            raw = getattr(node, "last_raw_obs", None)
            if isinstance(raw, dict):
                return raw
            node = getattr(node, "env", None)
        return None

    # -- Gym API --------------------------------------------------------
    def reset(self, **kwargs):
        result = self.env.reset(**kwargs)
        # Gymnasium reset returns (obs, info); tolerate legacy bare obs.
        obs, info = result if isinstance(result, tuple) else (result, {})

        self.episode += 1
        self.recorder.on_episode_start()

        # Reset event goes to UDP only; JSONL holds step lines exclusively so
        # the P4 replay reader sees a uniform stream (ADR-030 pseudocode).
        raw = self.last_raw_obs
        if raw is not None:
            self.telemetry.send_reset(raw, info, episode=self.episode)

        return (obs, info) if isinstance(result, tuple) else obs

    def step(self, action):
        result = self.env.step(action)
        obs, reward, terminated, truncated, info = result

        raw = self.last_raw_obs
        if raw is not None:
            self.telemetry.send_step(raw, action, reward, info, episode=self.episode)
            self.recorder.write_step(raw, action, reward, info, episode=self.episode)

        return obs, reward, terminated, truncated, info

    def close(self):
        # Flush the tail before closing the inner env / TCP client.
        try:
            self.recorder.flush()
        finally:
            self.recorder.close()
            self.telemetry.close()
            self.env.close()
