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
      TelemetryWrapper(WallEscapeActionWrapper(DemoAActionWrapper(EtgGymEnv)))
  with ``wall_escape=False`` by default (ADR-060). The middle layer sees the
  2D action the policy actually produced; the optional wall layer may remap a
  push-into-wall move before DemoA converts it to the 6D C# control vector.
- Episode numbering lives here: ``episode`` starts at 0 and increments on each
  ``reset()``; the first reset after construction is episode 1.
"""

from __future__ import annotations

import math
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
# ADR-060 stage 0 diagnostics. Stage 2 will reuse wall_dist normalized to
# [0,1] inside the new `wall` obs branch; here it stays in metres.
NEAR_WALL_DIST = 0.75  # metres from the nearest wall-cell boundary
# ADR-061: threat-aware escape scoring. Constants are diagnostics/A-B only;
# they do not enter reward, obs, action space or the C# plugin.
THREAT_LOOKAHEAD = 0.75  # metres ahead of the candidate move direction
BULLET_REF = 2.0  # metres; linear risk falloff
BULLET_WEIGHT = 1.5
ENEMY_REF = 3.0  # metres; small penalty, Stage 1 showed no enemy contacts
ENEMY_WEIGHT = 0.25
TTI_HORIZON = 0.75  # seconds; bullets arriving sooner count as full risk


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


# ---------------------------------------------------------------------------
# ADR-060: wallgeometry / wall-escape helpers (pure, no TCP)
# ---------------------------------------------------------------------------

def _player_xy(raw: dict[str, Any] | None) -> tuple[float, float] | None:
    player = (raw or {}).get("player") or {}
    try:
        return float(player["x"]), float(player["y"])
    except (KeyError, TypeError, ValueError):
        return None


def _room_center(raw: dict[str, Any] | None) -> tuple[float, float] | None:
    room = (raw or {}).get("room") or {}
    try:
        return (
            float(room.get("base_x", 0)) + float(room.get("dims_x", 0)) / 2.0,
            float(room.get("base_y", 0)) + float(room.get("dims_y", 0)) / 2.0,
        )
    except (TypeError, ValueError):
        return None


def wall_distance(raw: dict[str, Any] | None) -> float | None:
    """Shortest distance in metres from the player centre to a wall cell edge."""
    if not raw:
        return None
    pos = _player_xy(raw)
    cells = _wall_cells(raw)
    if pos is None or not cells:
        return None
    px, py = pos
    best = math.inf
    for cx, cy in cells:
        # Wall cells are 1m grid cells; subtract half a cell so a player
        # touching the boundary reports ~0 rather than 0.5.
        dx = max(0.0, abs(px - cx) - 0.5)
        dy = max(0.0, abs(py - cy) - 0.5)
        dist = math.hypot(dx, dy)
        if dist < best:
            best = dist
    return None if math.isinf(best) else best


def _move_hits_wall(raw: dict[str, Any] | None, move: int) -> bool:
    """True when the Dir8 move's look-ahead cell is a wall cell."""
    if not raw or move not in DIR8_VECTORS:
        return False
    pos = _player_xy(raw)
    cells = _wall_cells(raw)
    if pos is None or not cells:
        return False
    vx, vy = DIR8_VECTORS[move]
    cell = (int(pos[0] + vx * _WALL_MARGIN), int(pos[1] + vy * _WALL_MARGIN))
    return cell in cells


def _safe_wall_escape_dir8(raw: dict[str, Any] | None, original_move: int) -> int:
    """ADR-060 B1: geometry-only escape direction; no enemies or projectiles.

    Candidates are Dir8 moves whose look-ahead cell is not a wall. They are
    ranked by dot product with the vector towards the room centre, with the
    frozen ADR-039 candidate order as a deterministic tie-break. Returns the
    original move when no geometry is available or every direction is blocked.
    """
    if not raw or original_move not in DIR8_VECTORS:
        return original_move
    pos = _player_xy(raw)
    center = _room_center(raw)
    cells = _wall_cells(raw)
    if pos is None or center is None or not cells:
        return original_move
    ix, iy = center[0] - pos[0], center[1] - pos[1]
    norm = math.hypot(ix, iy)
    if norm < _CENTER_EPS:
        return original_move
    scored: list[tuple[float, int, int]] = []
    for direction, (vx, vy) in DIR8_VECTORS.items():
        cell = (int(pos[0] + vx * _WALL_MARGIN), int(pos[1] + vy * _WALL_MARGIN))
        if cell in cells:
            continue
        inward = (vx * ix + vy * iy) / norm
        order = (_DIR8_CANDIDATES.index(direction)
                 if direction in _DIR8_CANDIDATES else 99)
        scored.append((inward, -order, direction))
    if not scored:
        return original_move
    scored.sort(reverse=True)
    return scored[0][2]


# ---------------------------------------------------------------------------
# ADR-061: threat-aware escape candidate scoring (pure, no TCP)
# ---------------------------------------------------------------------------

def _projectile_items(raw: dict[str, Any] | None) -> list[Any]:
    """ADR-062: accept both telemetry-flat and live raw-obs containers."""
    value = (raw or {}).get("projectiles") or []
    if isinstance(value, dict):
        value = value.get("items") or []
    return list(value) if isinstance(value, (list, tuple)) else []


def _enemy_items(raw: dict[str, Any] | None) -> list[Any]:
    """ADR-062: live raw obs keeps enemies under room, fixtures use top level."""
    room = (raw or {}).get("room") or {}
    value = room.get("enemies")
    if value is None:
        value = (raw or {}).get("enemies") or []
    if isinstance(value, dict):
        value = value.get("items") or []
    return list(value) if isinstance(value, (list, tuple)) else []


def _point_threat(raw: dict[str, Any] | None, tx: float, ty: float) -> dict[str, float]:
    """Bullet/enemy risk at a candidate destination point.

    Bullet risk combines proximity with time-to-impact: a bullet closing within
    ``TTI_HORIZON`` counts fully, while a receding/far bullet is discounted.
    Enemy risk is kept small because Stage 1 showed zero enemy-contact hits.
    Containers are normalized by ADR-062 so live ``last_raw_obs`` works.
    """
    result = {"bullet_risk": 0.0, "enemy_risk": 0.0, "nearest_bullet": 99.0,
              "bullets_near": 0.0}
    if not raw:
        return result
    for bullet in _projectile_items(raw):
        try:
            bx, by = float(bullet["x"]), float(bullet["y"])
            bvx, bvy = float(bullet.get("vx", 0.0)), float(bullet.get("vy", 0.0))
            radius = float(bullet.get("radius", 0.188))
        except (KeyError, TypeError, ValueError):
            continue
        dist = math.hypot(tx - bx, ty - by)
        result["nearest_bullet"] = min(result["nearest_bullet"], dist)
        if dist > BULLET_REF:
            continue
        result["bullets_near"] += 1.0
        proximity = 1.0 - dist / BULLET_REF
        closing = (bvx * (tx - bx) + bvy * (ty - by)) / max(dist, 1e-6)
        if closing <= 0.0:
            temporal = 0.3
        else:
            tti = max(0.0, dist - (0.5 + radius)) / closing
            temporal = 1.0 if tti <= TTI_HORIZON else 0.3
        result["bullet_risk"] += proximity * temporal
    for enemy in _enemy_items(raw):
        try:
            ex, ey = float(enemy["x"]), float(enemy["y"])
        except (KeyError, TypeError, ValueError):
            continue
        dist = math.hypot(tx - ex, ty - ey)
        if dist < ENEMY_REF:
            result["enemy_risk"] += 1.0 - dist / ENEMY_REF
    return result


def _threat_escape_dir8(
    raw: dict[str, Any] | None, original_move: int
) -> tuple[int, dict[str, Any]]:
    """ADR-061: geometry-safe + threat-lowest escape direction.

    Returns the chosen Dir8 and a diagnostic dict with the geometry inward
    score, threat components, and final score for both the original and the
    selected move. Falls back to the geometry-only chooser when raw geometry
    is unavailable.
    """
    empty = {
        "original_score": 0.0, "selected_score": 0.0,
        "nearest_bullet": None, "bullets_near": 0,
    }
    if not raw or original_move not in DIR8_VECTORS:
        return original_move, empty
    pos = _player_xy(raw)
    center = _room_center(raw)
    cells = _wall_cells(raw)
    if pos is None or center is None or not cells:
        return original_move, empty
    ix, iy = center[0] - pos[0], center[1] - pos[1]
    norm = math.hypot(ix, iy)
    if norm < _CENTER_EPS:
        return original_move, empty

    candidates: list[dict[str, Any]] = []
    for direction, (vx, vy) in DIR8_VECTORS.items():
        cell = (int(pos[0] + vx * _WALL_MARGIN), int(pos[1] + vy * _WALL_MARGIN))
        if cell in cells:
            continue
        tx = pos[0] + vx * THREAT_LOOKAHEAD
        ty = pos[1] + vy * THREAT_LOOKAHEAD
        threat = _point_threat(raw, tx, ty)
        inward = (vx * ix + vy * iy) / norm
        score = (
            inward
            - BULLET_WEIGHT * min(threat["bullet_risk"], 2.0)
            - ENEMY_WEIGHT * min(threat["enemy_risk"], 1.0)
        )
        order = (_DIR8_CANDIDATES.index(direction)
                 if direction in _DIR8_CANDIDATES else 99)
        candidates.append({
            "direction": direction, "score": score, "inward": inward,
            "bullet_risk": threat["bullet_risk"], "enemy_risk": threat["enemy_risk"],
            "nearest_bullet": threat["nearest_bullet"],
            "bullets_near": threat["bullets_near"], "order": order,
        })
    if not candidates:
        return original_move, empty

    ovx, ovy = DIR8_VECTORS[original_move]
    orig_threat = _point_threat(
        raw, pos[0] + ovx * THREAT_LOOKAHEAD, pos[1] + ovy * THREAT_LOOKAHEAD
    )
    orig_inward = (ovx * ix + ovy * iy) / norm
    original_score = (
        orig_inward
        - BULLET_WEIGHT * min(orig_threat["bullet_risk"], 2.0)
        - ENEMY_WEIGHT * min(orig_threat["enemy_risk"], 1.0)
    )
    best = max(candidates, key=lambda c: (c["score"], -c["order"]))
    return best["direction"], {
        "original_score": round(original_score, 4),
        "selected_score": round(best["score"], 4),
        "selected_bullet_risk": round(best["bullet_risk"], 4),
        "selected_enemy_risk": round(best["enemy_risk"], 4),
        "nearest_bullet": (None if best["nearest_bullet"] >= 99.0
                           else round(best["nearest_bullet"], 4)),
        "bullets_near": int(best["bullets_near"]),
        "selected_inward": round(best["inward"], 4),
    }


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
        *,
        directed_only: bool = False,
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
        self.directed_only = directed_only
        if directed_only and not self.roll_enabled:
            raise ValueError("Directed rolls require the roll button")
        self._roll_direction = 0
        self._last_nonzero_move = 0
        self._last_requested_roll = 0
        self._last_effective_roll = 0

    def reset(self, **kwargs: Any):
        self._roll_direction = 0
        result = self.env.reset(**kwargs)
        self._last_nonzero_move = 0
        self._last_requested_roll = 0
        self._last_effective_roll = 0
        return result

    def action(self, act: Any) -> np.ndarray:
        if self.directed_only:
            raw = np.asarray(act)
            if raw.dtype.kind not in "iu" or not self.action_space.contains(raw):
                raise ValueError("Expected an integer direction and roll button")
            direction, button = raw
            if (button and (not direction or self._last_effective_roll)
                    or self._roll_direction and (direction != self._roll_direction or button)):
                raise ValueError("Illegal directed roll command")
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
        # Forced input otherwise steers the roll on every game frame. Preserve
        # the button (including releases), but ignore steering until landing.
        if self._roll_direction:
            move = self._roll_direction
        elif move != 0:
            self._last_nonzero_move = move
        # ADR-039 fallback applies only to a roll that is actually delivered;
        # a suppressed roll must not inject an artificial movement direction.
        if self._last_effective_roll != 0 and move == 0:
            move = _safe_roll_dir8(self.last_raw_obs, self._last_nonzero_move)
        return np.array([move, 0, 0, self._last_effective_roll, 0, 0], dtype=np.int64)

    def step(self, action):
        locked = bool(self._roll_direction)
        sent = self.action(action)
        result = self.env.step(sent)
        obs, reward, terminated, truncated, info = result
        if self.roll_enabled:
            player = (self.last_raw_obs or {}).get("player") or {}
            # Arm only on a confirmed roll, using the actual direction even
            # when [0, 1] was mapped to a wall-aware fallback.
            self._roll_direction = (
                int(sent[0]) if player.get("rolling") and (locked or sent[3]) else 0
            )
        if isinstance(info, dict):
            # ADR-053 additive evidence: keep requested vs delivered roll
            # explicit so an A/B run can be audited from JSONL/telemetry.
            info = dict(info)
            info["requested_roll"] = int(self._last_requested_roll)
            info["effective_roll"] = int(self._last_effective_roll)
            info["roll_disabled"] = not self.roll_enabled
            # ADR-055: distinguish structural [9,1] from ADR-053's [9,2]+off.
            info["move_only"] = bool(self.move_only)
            if self.roll_enabled:
                info["effective_move"] = int(sent[0])
                info["roll_direction_locked"] = locked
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


class WallEscapeActionWrapper(gym.ActionWrapper):
    """ADR-060/061: optional wall-push remap, geometry-only or threat-aware.

    Construction order is ``TelemetryWrapper(WallEscapeActionWrapper(
    DemoAActionWrapper(base)))``. The policy action still has the DemoA shape
    ``[move, roll]``; only ``move`` may be replaced when ``wall_escape=True``
    and the original move points into a wall while the player is near one.

    ``threat_aware=True`` switches the candidate ranking from pure geometry
    (ADR-060, which relocated damage into the right-side bullet lane) to
    geometry-safe + bullet/enemy risk (ADR-061). Both are A/B diagnostics;
    training keeps ``wall_escape=False`` unless explicitly approved.
    """

    def __init__(
        self,
        env: gym.Env,
        wall_escape: bool = False,
        threat_aware: bool = False,
    ) -> None:
        super().__init__(env)
        self.wall_escape = bool(wall_escape)
        self.threat_aware = bool(threat_aware)
        self._last_original_move = 0
        self._last_effective_move = 0
        self._last_near_wall = False
        self._last_wall_dist: float | None = None
        self._last_pushing_wall = False
        self._last_applied = False
        self._last_threat: dict[str, Any] = {}

    def reset(self, **kwargs: Any):
        result = self.env.reset(**kwargs)
        self._last_original_move = 0
        self._last_effective_move = 0
        self._last_near_wall = False
        self._last_wall_dist = None
        self._last_pushing_wall = False
        self._last_applied = False
        self._last_threat = {}
        return result

    def action(self, act: Any) -> np.ndarray:
        a = np.asarray(act, dtype=np.int64).reshape(-1)
        move = int(a[0]) if a.size else 0
        raw = self.last_raw_obs
        dist = wall_distance(raw)
        near = dist is not None and dist <= NEAR_WALL_DIST
        original_pushing = _move_hits_wall(raw, move) if move else False

        effective = move
        applied = False
        self._last_threat = {}
        if self.wall_escape and near and original_pushing:
            if self.threat_aware:
                candidate, threat = _threat_escape_dir8(raw, move)
                self._last_threat = threat
            else:
                candidate = _safe_wall_escape_dir8(raw, move)
            if candidate != move:
                effective = candidate
                applied = True

        self._last_original_move = move
        self._last_effective_move = effective
        self._last_near_wall = bool(near)
        self._last_wall_dist = dist
        # ADR-060: pushing_wall is about the action actually delivered to DemoA.
        self._last_pushing_wall = (
            _move_hits_wall(raw, effective) if effective else False
        )
        self._last_applied = bool(applied)

        out = a.copy()
        if out.size:
            out[0] = effective
        return out

    def step(self, action):
        result = super().step(action)
        obs, reward, terminated, truncated, info = result
        if isinstance(info, dict):
            info = dict(info)
            info["near_wall"] = bool(self._last_near_wall)
            info["wall_dist"] = (
                float(self._last_wall_dist)
                if self._last_wall_dist is not None else -1.0
            )
            info["pushing_wall"] = bool(self._last_pushing_wall)
            info["wall_escape_enabled"] = bool(self.wall_escape)
            info["wall_escape_applied"] = bool(self._last_applied)
            info["wall_escape_original_move"] = int(self._last_original_move)
            info["wall_escape_effective_move"] = int(self._last_effective_move)
            # ADR-061: additive threat diagnostics, only meaningful when
            # threat_aware=True and a remap was considered.
            info["threat_aware_enabled"] = bool(self.threat_aware)
            info["threat_score_original"] = float(
                self._last_threat.get("original_score", 0.0)
            )
            info["threat_score_selected"] = float(
                self._last_threat.get("selected_score", 0.0)
            )
            info["threat_bullets_near"] = int(
                self._last_threat.get("bullets_near", 0)
            )
            info["threat_nearest_bullet"] = float(
                self._last_threat.get("nearest_bullet") or -1.0
            )
            result = (obs, reward, terminated, truncated, info)
        return result

    @property
    def last_raw_obs(self) -> dict[str, Any] | None:
        inner = _find_env_attr(self.env, "last_raw_obs")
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
            # ADR-065: in human teleop the TCP action is only a heartbeat; the
            # expert action to record is the game-observed human input
            # (move-only [move, 0]). ADR-070: in hybrid takeover mode only the
            # steps where the human actually took over are relabelled; policy-
            # controlled steps keep the policy action that was executed.
            record_action = action
            if isinstance(info, dict) and info.get("human_active"):
                hybrid = bool(info.get("human_hybrid", False))
                if (not hybrid) or bool(info.get("human_takeover", False)):
                    record_action = [int(info.get("human_move", 0)), 0]
            self.telemetry.send_step(raw, record_action, reward, info,
                                    episode=self.episode, policy=policy)
            self.recorder.write_step(raw, record_action, reward, info,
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
