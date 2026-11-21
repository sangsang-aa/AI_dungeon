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
  S3's ``DemoAActionWrapper`` job, to be stacked *inside* this wrapper:
      TelemetryWrapper(DemoAActionWrapper(EtgGymEnv))
  so this layer sees the 2D action the policy actually produced.
- Episode numbering lives here: ``episode`` starts at 0 and increments on each
  ``reset()``; the first reset after construction is episode 1.
"""

from __future__ import annotations

from typing import Any

import gymnasium as gym

from .recorder import SessionRecorder
from .telemetry import Telemetry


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
        """Forward the inner env's raw obs through the wrapper chain."""
        inner = getattr(self.env, "last_raw_obs", None)
        return inner if isinstance(inner, dict) else None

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
