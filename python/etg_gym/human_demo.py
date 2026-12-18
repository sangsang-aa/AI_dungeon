"""ADR-064 human teleop demo helpers.

This module is intentionally offline-safe: the pure key mapping, episode
classifier and gate computation have no TCP / pygame dependency, so they can be
unit-tested without the game. ``HumanInfoWrapper`` is a tiny gym wrapper that
injects additive ADR-064 info *before* ``TelemetryWrapper`` records the step.
The policy action is the structural move-only vector ``[move, 0]`` (second
dimension has size 1); roll is never produced.
"""

from __future__ import annotations

import math
import time
from typing import Any, Iterable

import gymnasium as gym

# ADR-064 stage 0 is move-only. The policy action is [move] with move in 0..8;
# roll is structurally absent and the delivered C# roll is always 0.
MOVE_ONLY_NVEC: tuple[int, ...] = (9,)
TICK_HZ = 15
SUCCESS_SECONDS = 60.0
# env truncation fires at game_time >= 60.0; allow a small float tolerance.
SUCCESS_TOLERANCE = 0.5
MIN_EPISODES = 5
MIN_SUCCESSES = 3
# ADR-066: gate is "at least 3/5 successes, at most 2/5 failures" (the original
# ADR-064 wording "at least 2 failures" was a transcription error that forced
# exactly 3+2 and rejected a 5/5-success run).
MAX_FAILURES = 2
# ADR-065: mirrors Plugin.cs HumanDeadzone / QuantizeDir8.
HUMAN_DEADZONE = 0.20

# Normalized key names produced by scripts/record_human_demo.py.
_UP = {"w", "up"}
_DOWN = {"s", "down"}
_LEFT = {"a", "left"}
_RIGHT = {"d", "right"}

# Dir8 indices are frozen in wrappers.DIR8_VECTORS / Plugin.cs Dir8().
MOVE_TO_VECTOR: dict[int, tuple[float, float]] = {
    0: (0.0, 0.0),
    1: (0.0, 1.0),
    2: (0.7071, 0.7071),
    3: (1.0, 0.0),
    4: (0.7071, -0.7071),
    5: (0.0, -1.0),
    6: (-0.7071, -0.7071),
    7: (-1.0, 0.0),
    8: (-0.7071, 0.7071),
}


def quantize_move(x: float, y: float, deadzone: float = HUMAN_DEADZONE) -> int:
    """ADR-065: mirror of C# ``QuantizeDir8`` (same frozen Dir8 enum).

    Continuous game move vector -> Dir8 index; vectors shorter than
    ``deadzone`` map to 0 (no move). Python ``round`` and Unity
    ``Mathf.RoundToInt`` both use round-half-to-even, keeping the two
    implementations aligned.
    """
    if x * x + y * y < deadzone * deadzone:
        return 0
    angle = math.degrees(math.atan2(y, x))  # 0 = +x, CCW positive
    sector = int(round(angle / 45.0))
    if sector < 0:
        sector += 8
    sector %= 8
    return {0: 3, 1: 2, 2: 1, 3: 8, 4: 7, 5: 6, 6: 5, 7: 4}[sector]


def normalize_keys(keys: Iterable[str] | None) -> set[str]:
    """Lowercase/strip key names; unknown names are ignored by keys_to_move."""
    return {str(key).strip().lower() for key in (keys or ())}


def keys_to_move(keys: Iterable[str] | None) -> int:
    """Map currently held direction keys to the frozen Dir8 move index.

    Opposite axes cancel to 0. Diagonals use the same indices as
    ``DemoAActionWrapper`` / the C# plugin. ``space``/``enter``/``escape`` are
    control keys and never produce a move.
    """
    pressed = normalize_keys(keys)
    up = bool(pressed & _UP)
    down = bool(pressed & _DOWN)
    left = bool(pressed & _LEFT)
    right = bool(pressed & _RIGHT)
    if up and down:
        vertical = 0
    elif up:
        vertical = 1
    elif down:
        vertical = -1
    else:
        vertical = 0
    if left and right:
        horizontal = 0
    elif right:
        horizontal = 1
    elif left:
        horizontal = -1
    else:
        horizontal = 0
    if vertical == 0 and horizontal == 0:
        return 0
    if vertical > 0 and horizontal > 0:
        return 2
    if vertical < 0 and horizontal > 0:
        return 4
    if vertical < 0 and horizontal < 0:
        return 6
    if vertical > 0 and horizontal < 0:
        return 8
    return 3 if horizontal > 0 else 7 if horizontal < 0 else 1 if vertical > 0 else 5


def build_demo_info(
    move: int,
    episode: int,
    *,
    wall_time: float | None = None,
    unix_time: float | None = None,
    outcome_hint: str = "running",
) -> dict[str, Any]:
    """Additive ADR-064 fields injected into every recorded step."""
    now_wall = time.monotonic() if wall_time is None else float(wall_time)
    now_unix = time.time() if unix_time is None else float(unix_time)
    return {
        "demo_source": "human",
        "demo_move": int(move),
        "demo_roll_forced": 0,
        "demo_timestamp_wall": round(now_wall, 6),
        "demo_timestamp_unix": round(now_unix, 6),
        "demo_episode": int(episode),
        "demo_outcome_hint": str(outcome_hint),
    }


def classify_episode(stats: dict[str, Any]) -> str:
    """Classify one completed episode into success/failure/interrupted/invalid.

    ``stats`` keys: ``interrupted``, ``reason``, ``death_delta``,
    ``escape_count``, ``fixed``, ``survival_s``. An episode is a success only
    when it reached the 60s truncation with no death and a valid fixed arena
    (``fixed=true`` and ``escape_count=0``).
    """
    if bool(stats.get("interrupted", False)) or str(stats.get("reason", "")) in {
        "user_abort", "tcp_error", "interrupted",
    }:
        return "interrupted"
    if bool(stats.get("fixed", False)) is False or int(stats.get("escape_count", -1)) != 0:
        return "invalid_arena"
    if int(stats.get("death_delta", 0)) > 0 or str(stats.get("reason", "")) in {
        "death", "aborted_failure",
    }:
        return "failure"
    if str(stats.get("reason", "")) == "timeout" and float(
        stats.get("survival_s", 0.0)
    ) >= SUCCESS_SECONDS - SUCCESS_TOLERANCE:
        return "success"
    return "interrupted"


def compute_gate(episodes: list[dict[str, Any]]) -> dict[str, Any]:
    """Human demo gate (ADR-064, corrected by ADR-066).

    5 episodes, >=3 clean 60s successes, <=2 failures (0-2 allowed), no
    interrupted/invalid episodes. The original ADR-064 wording said ">=2
    failures"; that forced exactly 3+2 and rejected a 5/5-success run, so
    ADR-066 corrected it to the intended "at most 2 failures".
    """
    outcomes = [str(ep.get("outcome", classify_episode(ep))) for ep in episodes]
    successes = outcomes.count("success")
    failures = outcomes.count("failure")
    interrupted = outcomes.count("interrupted")
    invalid = outcomes.count("invalid_arena")
    checks = {
        "episodes_eq_5": len(episodes) == MIN_EPISODES,
        "failures_le_2": failures <= MAX_FAILURES,
        "successes_ge_3": successes >= MIN_SUCCESSES,
        "no_interrupted": interrupted == 0,
        "no_invalid_arena": invalid == 0,
    }
    return {
        "stage": "ADR-064 stage 0 human teleop baseline",
        "episodes": len(episodes),
        "successes": successes,
        "failures": failures,
        "interrupted": interrupted,
        "invalid_arena": invalid,
        "checks": checks,
        "pass": all(checks.values()),
    }


def compute_gate_v2(episodes: list[dict[str, Any]]) -> dict[str, Any]:
    """ADR-065 gate = ADR-064 gate + human-input validity hard checks.

    Adds ``human_roll_all_zero`` (move-only: the human must never roll) and
    ``nonzero_action_steps_gt_0`` (the recorded expert actions cannot be all
    zero like the invalid ADR-064 live run).
    """
    base = compute_gate(episodes)
    roll_steps = sum(int(ep.get("roll_steps", 0)) for ep in episodes)
    nonzero = sum(int(ep.get("nonzero_action_steps", 0)) for ep in episodes)
    checks = dict(base["checks"])
    checks["human_roll_all_zero"] = roll_steps == 0
    checks["nonzero_action_steps_gt_0"] = nonzero > 0
    out = dict(base)
    out["stage"] = "ADR-065 human teleop baseline"
    out["checks"] = checks
    out["roll_steps"] = roll_steps
    out["nonzero_action_steps"] = nonzero
    out["pass"] = all(checks.values())
    return out


class HumanTeleopInfoWrapper(gym.Wrapper):
    """ADR-065: additive demo metadata for C#-observed human input.

    Sits inside ``TelemetryWrapper`` and wraps ``EtgGymEnv(human_teleop=True)``
    directly (no pygame, no action remap). The expert action is read from the
    obs additive ``human_move``; ``demo_move`` is filled after the step so it
    is never stale.
    """

    def __init__(self, env: gym.Env) -> None:
        super().__init__(env)
        self.episode = 0
        self.outcome_hint = "running"

    def set_episode(self, episode: int, outcome_hint: str = "running") -> None:
        self.episode = int(episode)
        self.outcome_hint = str(outcome_hint)

    def step(self, action: Any):
        obs, reward, terminated, truncated, info = self.env.step(action)
        info = dict(info)
        move = int(info.get("human_move", 0))
        info.update(
            build_demo_info(move, self.episode, outcome_hint=self.outcome_hint)
        )
        info["demo_move_origin"] = "game_input"
        return obs, reward, terminated, truncated, info

    @property
    def last_raw_obs(self) -> dict[str, Any] | None:
        inner: Any = self.env
        for _ in range(8):
            if inner is None:
                break
            if hasattr(inner, "last_raw_obs"):
                raw = getattr(inner, "last_raw_obs")
                if isinstance(raw, dict):
                    return raw
            inner = getattr(inner, "env", None)
        return None


class HumanInfoWrapper(gym.Wrapper):
    """Inject additive ADR-064 info before TelemetryWrapper records the step.

    The caller sets the per-step extra dict via :meth:`set_extra`. The wrapper
    never changes obs, reward, action, termination or truncation; it only
    copies additive fields into the info dict so replay/BC keeps the exact
    policy-side ``[move]`` action and the human timestamp.
    """

    def __init__(self, env: gym.Env) -> None:
        super().__init__(env)
        self.extra: dict[str, Any] = {}

    def set_extra(self, extra: dict[str, Any] | None = None, **kwargs: Any) -> None:
        merged = dict(extra or {})
        merged.update(kwargs)
        self.extra = merged

    def step(self, action: Any):
        result = self.env.step(action)
        obs, reward, terminated, truncated, info = result
        if self.extra:
            info = dict(info)
            info.update(self.extra)
        return obs, reward, terminated, truncated, info
