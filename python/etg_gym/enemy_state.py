"""Offline per-enemy state. No actor IDs, action labels, history or future receipts."""
from dataclasses import dataclass
import math

import numpy as np

from .course_survival import OFFSETS, TIMES_ALL
from .mpc import PILOT_HIGH, PILOT_LOW, RADIUS

VERSION = "enemy-state-v1"
SAMPLES = (4, 8)


@dataclass(frozen=True)
class Gun:
    dx: float
    dy: float
    distance: float
    cos: float
    sin: float
    configured: bool
    prefire: bool | None


@dataclass(frozen=True)
class Enemy:
    dx: float
    dy: float
    center: float
    radius: float
    gap: float
    direction: tuple[float, float] | None
    relative_velocity: tuple[float, float]
    approach: float | None
    gun: Gun | None


def _num(obj, key):
    val = obj.get(key)
    if type(val) not in (int, float) or not math.isfinite(val):
        raise ValueError(f"invalid {key}")
    return float(val)


def _gun(g, p):
    if g is None:
        return None
    if not isinstance(g, dict) or type(g.get("configured")) is not bool:
        raise ValueError("invalid gun")
    state = g.get("prefire")
    if state is not None and (type(state) is not bool or not g["configured"]):
        raise ValueError("invalid prefire")
    dx, dy = _num(g, "x")-p[0], _num(g, "y")-p[1]
    theta = math.radians(_num(g, "angle") % 360)
    return Gun(dx, dy, math.hypot(dx, dy), math.cos(theta), math.sin(theta),
               g["configured"], state)


def observe_enemies(raw):
    """One row per source in snapshot order, keeping the gun attached to its owner.

    None distinguishes missing gun, unknown prefire and undefined radial quantities.
    Raw velocity may be a plugin fallback zero. Gap is only a circular approximation.
    """
    player = raw["player"]
    px, py, vx, vy = (_num(player, k) for k in ("x", "y", "vx", "vy"))
    rows = []
    for e in raw["room"]["enemies"]:
        dx, dy = _num(e, "x")-px, _num(e, "y")-py
        rx, ry = _num(e, "vx")-vx, _num(e, "vy")-vy
        radius = _num(e, "radius")
        if radius <= 0:
            raise ValueError("nonpositive radius")
        d = math.hypot(dx, dy)
        direction = (dx/d, dy/d) if d else None
        speed = -(direction[0]*rx + direction[1]*ry) if direction else None
        rows.append(Enemy(dx, dy, d, radius, d-radius-RADIUS, direction, (rx, ry),
                          speed, _gun(e.get("gun"), (px, py))))
    return tuple(rows)


def candidate_gaps(raw):
    """[17 actions, enemies in original order, two horizons] in tiles."""
    room, p = raw["room"], raw["player"]
    if not room["fixed"] or (room["dims_x"], room["dims_y"]) != (20, 20):
        raise ValueError("requires fixed 20x20 room")
    pos = np.array([_num(p, "x")-_num(room, "base_x"), _num(p, "y")-_num(room, "base_y")])
    travel = np.clip(pos + OFFSETS[:, SAMPLES], PILOT_LOW, PILOT_HIGH) - pos
    rows = observe_enemies(raw)
    if not rows:
        return np.empty((17, 0, len(SAMPLES)))
    delta = np.array([(r.dx, r.dy) for r in rows])
    velocity = np.array([(e["vx"], e["vy"]) for e in room["enemies"]])
    future = delta[:, None, :] + velocity[:, None, :] * TIMES_ALL[list(SAMPLES), None]
    sep = np.linalg.norm(future - travel[:, None], axis=-1)
    return sep - np.array([r.radius for r in rows])[:, None] - RADIUS
