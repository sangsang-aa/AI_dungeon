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


def _find_env_attr(env: Any, name: str, default: Any = None) -> Any:
    """Walk a gym wrapper chain for a custom attribute.

    ``gymnasium.Wrapper`` does not proxy arbitrary attributes, so anything
    defined only on ``EtgGymEnv`` (``last_raw_obs``, ``nonfinite_obs_fields``)
    must be found by traversing ``.env`` explicitly.
    """
    node = env
    seen: set[int] = set()
    while node is not None and id(node) not in seen:
        seen.add(id(node))
        value = getattr(node, name, None)
        if value is not None:
            return value
        node = getattr(node, "env", None)
    return default


# ADR-039: Dir8 index -> (dx, dy), y positive up. Frozen to match Plugin.cs
# Dir8() at game/EtgGym/Plugin.cs:1825-1839.
DIR8_VECTORS: dict[int, tuple[float, float]] = {
    1: (0.0, 1.0),
    2: (0.7071, 0.7071),
    3: (1.0, 0.0),
    4: (0.7071, -0.7071),
    5: (0.0, -1.0),
    6: (-0.7071, -0.7071),
    7: (-1.0, 0.0),
    8: (-0.7071, 0.7071),
}
# Candidate order when the dominant direction points into a wall: the main
# axis first, then the other axis (ADR-039 "退到离墙更远的轴"), then diagonals.
_DIR8_CANDIDATES: tuple[int, ...] = (3, 1, 7, 5, 2, 4, 6, 8)
_CENTER_EPS = 0.2
_WALL_MARGIN = 1.0  # metres; look one C# wall cell ahead when checking a roll


def _dominant_dir8(dx: float, dy: float) -> int:
    """Map a 2D vector to the nearest Dir8 index (ADR-039).

    The larger absolute component picks the primary sign; when the smaller
    component is at least half as large the diagonal is used. Never returns 0.
    """
    ax, ay = abs(dx), abs(dy)
    if ax < _CENTER_EPS and ay < _CENTER_EPS:
        return 0
    sx = 1 if dx >= 0 else -1
    sy = 1 if dy >= 0 else -1
    if ax >= ay * 2.0:
        return 3 if sx > 0 else 7
    if ay >= ax * 2.0:
        return 1 if sy > 0 else 5
    if sx > 0 and sy > 0:
        return 2
    if sx < 0 and sy > 0:
        return 8
    if sx < 0 and sy < 0:
        return 6
    return 4


def _wall_cells(raw: dict[str, Any]) -> set[tuple[int, int]]:
    """World-space 1m wall cells from the C# ``room.walls`` grid.

    ADR-039 note: the wrapper sees raw ``last_raw_obs`` (room-relative wall
    cells), not the packed 7-channel ``grid``; "grid channel 0 == wall" maps to
    membership in this set (world cell = base + room-relative cell).
    """
    room = raw.get("room") or {}
    base_x = int(room.get("base_x", 0))
    base_y = int(room.get("base_y", 0))
    cells: set[tuple[int, int]] = set()
    for cell in room.get("walls") or []:
        if not isinstance(cell, (list, tuple)) or len(cell) < 2:
            continue
        try:
            cells.add((base_x + int(cell[0]), base_y + int(cell[1])))
        except (TypeError, ValueError):
            continue
    return cells


def _safe_roll_dir8(raw: dict[str, Any] | None, last_nonzero_move: int) -> int:
    """ADR-039: choose a non-wall Dir8 for a roll-only action.

    Returns ``last_nonzero_move`` when the player is at the room centre or no
    observation is available, falling back to ``ROLL_FALLBACK_MOVE`` (3) only
    as a last resort. Pure function: safe to unit-test without the game.
    """
    if not raw:
        return last_nonzero_move if last_nonzero_move in DIR8_VECTORS else 3

    player = raw.get("player") or {}
    room = raw.get("room") or {}
    try:
        px = float(player.get("x", 0.0))
        py = float(player.get("y", 0.0))
        cx = float(room.get("base_x", 0)) + float(room.get("dims_x", 0)) / 2.0
        cy = float(room.get("base_y", 0)) + float(room.get("dims_y", 0)) / 2.0
    except (TypeError, ValueError):
        return last_nonzero_move if last_nonzero_move in DIR8_VECTORS else 3

    dx = cx - px
    dy = cy - py
    if abs(dx) < _CENTER_EPS and abs(dy) < _CENTER_EPS:
        return last_nonzero_move if last_nonzero_move in DIR8_VECTORS else 3

    wall_cells = _wall_cells(raw)
    preferred = _dominant_dir8(dx, dy)
    # Rotate candidates so the preferred direction is tried first, then the
    # other axis, then the rest. Preserves a deterministic order.
    ordered = [preferred] + [d for d in _DIR8_CANDIDATES if d != preferred]
    for direction in ordered:
        vx, vy = DIR8_VECTORS[direction]
        cell = (int(px + vx * _WALL_MARGIN), int(py + vy * _WALL_MARGIN))
        if cell not in wall_cells:
            return direction
    return last_nonzero_move if last_nonzero_move in DIR8_VECTORS else 3


class DemoAActionWrapper(gym.ActionWrapper):
    """S3-A 2D action space ``[move, roll]`` -> the 6D C# control vector.

    ``move`` indexes ``Dir8`` (0 = none, 3 = right); ``roll`` is a latch trigger.
    When rolling with no movement the C# side would fall back to ``aim``, so we
    supply a movement direction. ADR-039 replaces the old hard-coded ``move=3``
    with a centre-seeking, wall-aware direction: rolling into a wall produced
    68% frozen frames in deterministic evaluation. Shoot/reload/interact are
    always 0 in Demo A.
    """

    ROLL_FALLBACK_MOVE = 3  # Dir8 "right", last-resort default only

    def __init__(
        self,
        env: gym.Env,
        roll_enabled: bool = True,
        move_only: bool = False,
    ) -> None:
        super().__init__(env)
        # ADR-055: `move_only=True` truly removes the roll dimension from the
        # POLICY action space ([9,1] instead of [9,2]). This is distinct from
        # ADR-053 `roll_enabled=False`, which keeps [9,2] loadable for A/B and
        # only suppresses the roll delivered to C#. A [9,1] policy cannot
        # represent a roll at all and must be trained from scratch.
        self.move_only = bool(move_only)
        self.action_space = spaces.MultiDiscrete(
            [9, 1] if self.move_only else [9, 2]
        )
        # ADR-053 diagnostic switch: keep [9,2] and force delivered roll=0.
        # In move_only mode roll is structurally impossible, so it is always
        # disabled regardless of the `roll_enabled` argument.
        self.roll_enabled = False if self.move_only else bool(roll_enabled)
        self._last_nonzero_move = 0
        self._last_requested_roll = 0
        self._last_effective_roll = 0

    def reset(self, **kwargs: Any):
        result = self.env.reset(**kwargs)
        self._last_nonzero_move = 0
        self._last_requested_roll = 0
        self._last_effective_roll = 0
        return result

    def action(self, act: Any) -> np.ndarray:
        a = np.asarray(act, dtype=np.int64).reshape(-1)
        nvec = self.action_space.nvec.tolist()
        if a.shape != (2,) or not self.action_space.contains(a):
            raise ValueError(f"expected 2D action in MultiDiscrete({nvec}), got {a.tolist()}")
        move, roll = int(a[0]), int(a[1])
        # ADR-055: in move_only mode the roll logit dimension has nvec=1, so
        # `roll` can only ever be 0; make that invariant explicit.
        if self.move_only:
            roll = 0
        self._last_requested_roll = roll
        self._last_effective_roll = roll if self.roll_enabled else 0
        if move != 0:
            self._last_nonzero_move = move
        # ADR-039 fallback applies only to a roll that is actually delivered;
        # a suppressed roll must not inject an artificial movement direction.
        if self._last_effective_roll != 0 and move == 0:
            move = _safe_roll_dir8(self.last_raw_obs, self._last_nonzero_move)
        return np.array([move, 0, 0, self._last_effective_roll, 0, 0], dtype=np.int64)

    def step(self, action):
        result = super().step(action)
        obs, reward, terminated, truncated, info = result
        if isinstance(info, dict):
            # ADR-053 additive evidence: keep requested vs delivered roll
            # explicit so an A/B run can be audited from JSONL/telemetry.
            info = dict(info)
            info["requested_roll"] = int(self._last_requested_roll)
            info["effective_roll"] = int(self._last_effective_roll)
            info["roll_disabled"] = not self.roll_enabled
            # ADR-055: distinguish structural [9,1] from ADR-053's [9,2]+off.
            info["move_only"] = bool(self.move_only)
            result = (obs, reward, terminated, truncated, info)
        return result

    @property
    def last_raw_obs(self) -> dict[str, Any] | None:
        """Explicit forward: gymnasium.Wrapper does NOT proxy custom attrs."""
        inner = _find_env_attr(self.env, "last_raw_obs")
        return inner if isinstance(inner, dict) else None

    @property
    def nonfinite_obs_fields(self) -> int:
        """ADR-037: forward the base env's repaired non-finite count."""
        return int(_find_env_attr(self.env, "nonfinite_obs_fields", 0) or 0)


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
    policy_probe:
        Optional ADR-045 ``PolicyProbe``. Only consulted when telemetry is
        enabled and a model has been attached; otherwise no policy forward.
    """

    def __init__(
        self,
        env: gym.Env,
        telemetry: Telemetry | None = None,
        recorder: SessionRecorder | None = None,
        policy_probe: Any | None = None,
    ) -> None:
        super().__init__(env)
        self.telemetry = telemetry if telemetry is not None else Telemetry(enabled=False)
        self.recorder = recorder if recorder is not None else SessionRecorder(enabled=False)
        self.policy_probe = policy_probe
        self.episode = 0

    # -- raw obs access -------------------------------------------------
    @property
    def last_raw_obs(self) -> dict[str, Any] | None:
        """Find raw obs anywhere in the wrapper chain.

        gymnasium.Wrapper does not proxy arbitrary attributes, so a middle
        wrapper (e.g. S3-A's DemoAActionWrapper) must be traversed explicitly
        or telemetry/recorder would silently emit nothing.
        """
        inner = _find_env_attr(self.env, "last_raw_obs")
        return inner if isinstance(inner, dict) else None

    @property
    def nonfinite_obs_fields(self) -> int:
        """ADR-037: forward the repaired non-finite count for preflight JSON."""
        return int(_find_env_attr(self.env, "nonfinite_obs_fields", 0) or 0)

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

        # ADR-045: policy inspection runs on the *current* (post-step) obs and
        # only when telemetry is on. --no-udp or an unattached probe is a true
        # no-op: no model.policy.forward() at all.
        policy = None
        if self.telemetry.enabled and self.policy_probe is not None:
            policy = self.policy_probe.maybe_observe(obs)

        raw = self.last_raw_obs
        if raw is not None:
            self.telemetry.send_step(raw, action, reward, info,
                                    episode=self.episode, policy=policy)
            self.recorder.write_step(raw, action, reward, info,
                                     episode=self.episode, policy=policy)

        return obs, reward, terminated, truncated, info

    def close(self):
        # Flush the tail before closing the inner env / TCP client.
        try:
            self.recorder.flush()
        finally:
            self.recorder.close()
            self.telemetry.close()
            if self.policy_probe is not None:
                close = getattr(self.policy_probe, "close", None)
                if callable(close):
                    close()
            self.env.close()
