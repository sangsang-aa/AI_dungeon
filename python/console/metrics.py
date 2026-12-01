"""ADR-045 P3 console-side danger score.

Computes a 0-100 heuristic from the existing compact telemetry payload only:
player HP, nearest bullet centre distance, bullets within 2m and estimated
time to impact. No C# / obs schema changes and no player-radius acquisition:
the radius is fixed at 0.5m per ADR-045.
"""

from __future__ import annotations

import math
from typing import Any

PLAYER_RADIUS_M = 0.5
NEAR_NORM_M = 4.0
COUNT_RADIUS_M = 2.0
COUNT_NORM = 10.0
TTI_NORM_S = 1.5
WEIGHTS = (0.4, 0.3, 0.2, 0.1)  # near, count, hp, tti


def _number(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def compute_danger(payload: dict[str, Any]) -> float:
    """Return danger in [0, 100]; malformed payloads degrade to 0."""
    player = payload.get("player") or {}
    px = _number(player.get("x"))
    py = _number(player.get("y"))
    hp = _number(player.get("hp"))
    max_hp = _number(player.get("max_hp"))

    nearest = math.inf
    min_tti = math.inf
    within_2m = 0
    for bullet in payload.get("projectiles") or []:
        if not isinstance(bullet, dict):
            continue
        bx = _number(bullet.get("x"))
        by = _number(bullet.get("y"))
        vx = _number(bullet.get("vx"))
        vy = _number(bullet.get("vy"))
        distance = math.hypot(bx - px, by - py)
        if distance < nearest:
            nearest = distance
        if distance <= COUNT_RADIUS_M:
            within_2m += 1
        if distance <= 1e-6:
            min_tti = 0.0
            continue
        ux = (px - bx) / distance
        uy = (py - by) / distance
        closing = vx * ux + vy * uy
        if closing > 1e-6:
            tti = max(0.0, distance - PLAYER_RADIUS_M) / closing
            if tti < min_tti:
                min_tti = tti

    if math.isfinite(nearest):
        effective = max(0.0, nearest - PLAYER_RADIUS_M)
        n_near = _clamp(1.0 - effective / NEAR_NORM_M)
    else:
        n_near = 0.0
    n_count = _clamp(within_2m / COUNT_NORM)
    n_tti = _clamp(1.0 - min_tti / TTI_NORM_S) if math.isfinite(min_tti) else 0.0
    n_hp = _clamp(1.0 - hp / max_hp) if max_hp > 0 else 0.0

    score = 100.0 * (
        WEIGHTS[0] * n_near
        + WEIGHTS[1] * n_count
        + WEIGHTS[2] * n_hp
        + WEIGHTS[3] * n_tti
    )
    return round(_clamp(score / 100.0) * 100.0, 1)
