"""Pure observation packing for the S2 C# JSON v2 contract.

Coordinates are metres; the grid is a 16m x 16m window around the player,
64 x 64 cells at 0.25m per cell. Walls come from C# as room-relative 1m cells.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

GRID_CHANNELS = 7
GRID_SIZE = 64
GRID_RES = 0.25
GRID_HALF = GRID_SIZE * GRID_RES / 2.0
WALL_CELL = 1.0
RADAR_CELLS = 8
RADAR_SCALE_POS = 8.0
RADAR_SCALE_VEL = 20.0
NEAR_MISS_RADIUS = 0.6

# ADR-075: obs v3 (relative-position observation, NO player self velocity).
# grid: [walls, enemies, projectiles, player-centre]; scalars: 16 values incl.
# relative-to-centre vector and 4-side wall clearance; rays: 12 bullets x 5 +
# 4 enemies x 5 = 80 relative features.
V3_GRID_CHANNELS = 4
V3_SCALAR_DIM = 16
V3_BULLET_SLOTS = 12
V3_ENEMY_SLOTS = 4
V3_FEATURES_PER_SLOT = 5
V3_RAYS_DIM = (V3_BULLET_SLOTS + V3_ENEMY_SLOTS) * V3_FEATURES_PER_SLOT
V3_POS_SCALE = 8.0
V3_BULLET_VEL_SCALE = 20.0
V3_ENEMY_VEL_SCALE = 10.0
V3_CENTER_SCALE = 10.0
V3_WALL_CAP = 5.0
V4_BULLET_FEATURES = 7   # dx, dy, vx, vy, dist, urgency, threat
V4_SINGLE_EXTRA = 3      # max_urgency, max_threat, dmg_proxy (single-frame)
V4_TRACKER_EXTRA = 4     # hp_loss, hot_dx, hot_dy, hot_freshness (episode tracker)
V4_EXTRA_SCALARS = V4_SINGLE_EXTRA + V4_TRACKER_EXTRA  # 7
V4_SCALAR_DIM = V3_SCALAR_DIM + V4_SINGLE_EXTRA        # 19 (env output)
V4_MODEL_SCALAR_DIM = V3_SCALAR_DIM + V4_EXTRA_SCALARS  # 23 (after tracker)
V4_RAYS_DIM = V3_BULLET_SLOTS * V4_BULLET_FEATURES + V3_ENEMY_SLOTS * V3_FEATURES_PER_SLOT  # 104
V4_PLAYER_RADIUS = 0.35
V4_ETA_SCALE = 1.0       # urgency = 1/(1+eta/ETA_SCALE); 1s -> 0.5
V4_BULLET_DAMAGE = 0.5   # ADR-081: user confirms each bullet costs 0.5 HP
# ADR-082 obs v4.1: enemy threat-forward; enemy slots 5 -> 7 features.
V4_ENEMY_FEATURES = 7     # dx, dy, vx, vy, dist, urgency, threat
V4_1_RAYS_DIM = (V3_BULLET_SLOTS * V4_BULLET_FEATURES
                 + V3_ENEMY_SLOTS * V4_ENEMY_FEATURES)  # 112 (draft said 116: corrected)
V4_ENEMY_RADIUS = 0.35    # contact radius for enemy ETA (same as player proxy)
V4_1_SPECIAL_DAMAGE = 1.0  # reserved for special projectiles with an explicit damage field
OBS_VERSIONS = ("v2", "v3", "v4", "v4.1")


def grid_obs(raw: dict[str, Any]) -> np.ndarray:
    grid = np.zeros((GRID_CHANNELS, GRID_SIZE, GRID_SIZE), dtype=np.float32)
    player = raw.get("player") or {}
    room = raw.get("room") or {}
    px = float(player.get("x", 0.0))
    py = float(player.get("y", 0.0))
    base_x = int(room.get("base_x", 0))
    base_y = int(room.get("base_y", 0))

    def gx(world_x: float) -> int:
        return int(math.floor((world_x - px) / GRID_RES + GRID_SIZE / 2.0))

    def gy(world_y: float) -> int:
        return int(math.floor((world_y - py) / GRID_RES + GRID_SIZE / 2.0))

    # Channel 0: walls. C# wall cells are 1m; each becomes a 4x4 subcell block.
    for cell in room.get("walls") or []:
        if not isinstance(cell, (list, tuple)) or len(cell) < 2:
            continue
        cx = base_x + int(cell[0])
        cy = base_y + int(cell[1])
        for ix in range(4):
            wx = cx + (ix + 0.5) / 4.0
            for iy in range(4):
                wy = cy + (iy + 0.5) / 4.0
                x = gx(wx)
                y = gy(wy)
                if 0 <= x < GRID_SIZE and 0 <= y < GRID_SIZE:
                    grid[0, y, x] = WALL_CELL

    # Channel 1: enemies.
    for enemy in room.get("enemies") or []:
        x = gx(float(enemy.get("x", 0.0)))
        y = gy(float(enemy.get("y", 0.0)))
        if 0 <= x < GRID_SIZE and 0 <= y < GRID_SIZE:
            grid[1, y, x] = 1.0

    # Channel 2: enemy projectiles (active only, already filtered by C#).
    for projectile in (raw.get("projectiles") or {}).get("items") or []:
        x = gx(float(projectile.get("x", 0.0)))
        y = gy(float(projectile.get("y", 0.0)))
        if 0 <= x < GRID_SIZE and 0 <= y < GRID_SIZE:
            grid[2, y, x] = 1.0

    # Channel 6: player at the centre.
    grid[6, GRID_SIZE // 2, GRID_SIZE // 2] = 1.0
    return grid


def scalar_obs(raw: dict[str, Any]) -> np.ndarray:
    player = raw.get("player") or {}
    room = raw.get("room") or {}
    max_hp = max(float(player.get("max_hp", 3.0)), 1.0)
    max_ammo = max(float(player.get("max_ammo", 1.0)), 1.0)
    values = [
        float(player.get("hp", 0.0)) / max_hp,
        float(player.get("armor", 0.0)) / 6.0,
        float(player.get("blanks", 0)) / 5.0,
        float(player.get("coins", 0)) / 500.0,
        float(player.get("keys", 0)) / 20.0,
        float(player.get("curse", 0.0)) / 10.0,
        float(player.get("ammo", 0)) / max_ammo,
        1.0 if player.get("reloading") else 0.0,
        float(player.get("gun_id", -1)) / 20.0,
        float(player.get("dodge_cd", 0.0)),
        1.0 if player.get("invuln") else 0.0,
        float(player.get("vx", 0.0)) / 10.0,
        float(player.get("vy", 0.0)) / 10.0,
        float(player.get("speed", 0.0)) / 10.0,
        float(room.get("all", 0)) / 10.0,
        float(room.get("clear", 0)) / 10.0,
        float(raw.get("time", 0.0)) / 60.0,
        float(room.get("floor", 0)) / 5.0,
        1.0 if room.get("sealed") else 0.0,
        1.0 if player.get("is_firing") else 0.0,
    ]
    return np.clip(np.asarray(values, dtype=np.float32), -1.0, 1.0)


def ray_obs(raw: dict[str, Any]) -> np.ndarray:
    player = raw.get("player") or {}
    items = (raw.get("projectiles") or {}).get("items") or []
    px = float(player.get("x", 0.0))
    py = float(player.get("y", 0.0))

    nearest: list[tuple[float, dict[str, Any]]] = []
    for item in items:
        dx = float(item.get("x", 0.0)) - px
        dy = float(item.get("y", 0.0)) - py
        dist = math.hypot(dx, dy)
        nearest.append((dist, item))
    nearest.sort(key=lambda pair: pair[0])

    rays = np.zeros(RADAR_CELLS * 4, dtype=np.float32)
    for i, (_, item) in enumerate(nearest[:RADAR_CELLS]):
        dx = float(item.get("x", 0.0)) - px
        dy = float(item.get("y", 0.0)) - py
        vx = float(item.get("vx", 0.0))
        vy = float(item.get("vy", 0.0))
        rays[i * 4 : i * 4 + 4] = (
            np.clip(dx / RADAR_SCALE_POS, -1.0, 1.0),
            np.clip(dy / RADAR_SCALE_POS, -1.0, 1.0),
            np.clip(vx / RADAR_SCALE_VEL, -1.0, 1.0),
            np.clip(vy / RADAR_SCALE_VEL, -1.0, 1.0),
        )
    return rays


def pack_obs_v2(raw: dict[str, Any]) -> dict[str, np.ndarray]:
    """Pack the frozen v2 Dict obs (grid 7ch / scalars 20 / rays 32).

    Kept unchanged for reproducibility of archived runs.
    """
    grid = np.nan_to_num(grid_obs(raw), nan=0.0, posinf=1.0, neginf=0.0)
    scalars = np.nan_to_num(scalar_obs(raw), nan=0.0, posinf=1.0, neginf=-1.0)
    rays = np.nan_to_num(ray_obs(raw), nan=0.0, posinf=1.0, neginf=-1.0)
    return {
        "grid": grid.astype(np.float32, copy=False),
        "scalars": scalars.astype(np.float32, copy=False),
        "rays": rays.astype(np.float32, copy=False),
    }


def _raw_items(value: Any) -> list[Any]:
    """Accept both a list and the live-obs ``{"items": [...]}`` container."""
    if isinstance(value, dict):
        value = value.get("items") or []
    return list(value) if isinstance(value, (list, tuple)) else []


def _raw_enemies(raw: dict[str, Any]) -> list[Any]:
    room = raw.get("room") or {}
    value = room.get("enemies")
    if value is None:
        value = raw.get("enemies")
    return _raw_items(value or [])


def grid_obs_v3(raw: dict[str, Any]) -> np.ndarray:
    """4-channel player-centred grid: walls, enemies, projectiles, player."""
    grid = np.zeros((V3_GRID_CHANNELS, GRID_SIZE, GRID_SIZE), dtype=np.float32)
    player = raw.get("player") or {}
    room = raw.get("room") or {}
    px = float(player.get("x", 0.0))
    py = float(player.get("y", 0.0))
    base_x = int(room.get("base_x", 0))
    base_y = int(room.get("base_y", 0))

    def gx(world_x: float) -> int:
        return int(math.floor((world_x - px) / GRID_RES + GRID_SIZE / 2.0))

    def gy(world_y: float) -> int:
        return int(math.floor((world_y - py) / GRID_RES + GRID_SIZE / 2.0))

    for cell in room.get("walls") or []:
        if not isinstance(cell, (list, tuple)) or len(cell) < 2:
            continue
        cx = base_x + int(cell[0])
        cy = base_y + int(cell[1])
        for ix in range(4):
            wx = cx + (ix + 0.5) / 4.0
            for iy in range(4):
                wy = cy + (iy + 0.5) / 4.0
                x = gx(wx)
                y = gy(wy)
                if 0 <= x < GRID_SIZE and 0 <= y < GRID_SIZE:
                    grid[0, y, x] = WALL_CELL

    for enemy in _raw_enemies(raw):
        try:
            x = gx(float(enemy.get("x", 0.0)))
            y = gy(float(enemy.get("y", 0.0)))
        except (TypeError, ValueError, AttributeError):
            continue
        if 0 <= x < GRID_SIZE and 0 <= y < GRID_SIZE:
            grid[1, y, x] = 1.0

    for projectile in _raw_items((raw.get("projectiles") or {}).get("items")
                                 if isinstance(raw.get("projectiles"), dict)
                                 else raw.get("projectiles")):
        try:
            x = gx(float(projectile.get("x", 0.0)))
            y = gy(float(projectile.get("y", 0.0)))
        except (TypeError, ValueError, AttributeError):
            continue
        if 0 <= x < GRID_SIZE and 0 <= y < GRID_SIZE:
            grid[2, y, x] = 1.0

    grid[3, GRID_SIZE // 2, GRID_SIZE // 2] = 1.0
    return grid


def _wall_clearances_v3(raw: dict[str, Any], px: float, py: float) -> tuple[float, float, float, float]:
    """Distance to nearest wall edge on the left/right/down/up sides (capped)."""
    room = raw.get("room") or {}
    base_x = int(room.get("base_x", 0))
    base_y = int(room.get("base_y", 0))
    cells: list[tuple[int, int]] = []
    for cell in room.get("walls") or []:
        if not isinstance(cell, (list, tuple)) or len(cell) < 2:
            continue
        try:
            cells.append((base_x + int(cell[0]), base_y + int(cell[1])))
        except (TypeError, ValueError):
            continue
    left = right = down = up = V3_WALL_CAP
    for cx, cy in cells:
        # wall square is [cx-0.5, cx+0.5] x [cy-0.5, cy+0.5]
        if abs(py - cy) <= 0.5 + 1e-6:
            if cx + 0.5 <= px + 1e-6:
                left = min(left, px - (cx + 0.5))
            if cx - 0.5 >= px - 1e-6:
                right = min(right, (cx - 0.5) - px)
        if abs(px - cx) <= 0.5 + 1e-6:
            if cy + 0.5 <= py + 1e-6:
                down = min(down, py - (cy + 0.5))
            if cy - 0.5 >= py - 1e-6:
                up = min(up, (cy - 0.5) - py)
    return (max(0.0, left), max(0.0, right), max(0.0, down), max(0.0, up))


def scalar_obs_v3(raw: dict[str, Any]) -> np.ndarray:
    """16 relative/context scalars; contains NO player self velocity."""
    player = raw.get("player") or {}
    room = raw.get("room") or {}
    max_hp = max(float(player.get("max_hp", 3.0)), 1.0)
    px = float(player.get("x", 0.0))
    py = float(player.get("y", 0.0))
    base_x = float(room.get("base_x", 0))
    base_y = float(room.get("base_y", 0))
    cx = base_x + float(room.get("dims_x", 0)) / 2.0
    cy = base_y + float(room.get("dims_y", 0)) / 2.0
    left, right, down, up = _wall_clearances_v3(raw, px, py)
    values = [
        float(player.get("hp", 0.0)) / max_hp,
        float(player.get("armor", 0.0)) / 6.0,
        float(player.get("blanks", 0)) / 5.0,
        float(player.get("dodge_cd", 0.0)),
        1.0 if player.get("invuln") else 0.0,
        float(room.get("all", 0)) / 10.0,
        float(room.get("clear", 0)) / 10.0,
        float(raw.get("time", 0.0)) / 60.0,
        1.0 if room.get("sealed") else 0.0,
        1.0 if player.get("is_firing") else 0.0,
        (cx - px) / V3_CENTER_SCALE,
        (cy - py) / V3_CENTER_SCALE,
        left / V3_CENTER_SCALE,
        right / V3_CENTER_SCALE,
        down / V3_CENTER_SCALE,
        up / V3_CENTER_SCALE,
    ]
    return np.clip(np.asarray(values, dtype=np.float32), -1.0, 1.0)


def ray_obs_v3(raw: dict[str, Any]) -> np.ndarray:
    """Relative entity vector: 12 nearest bullets + 4 nearest enemies, 5 each."""
    player = raw.get("player") or {}
    px = float(player.get("x", 0.0))
    py = float(player.get("y", 0.0))
    out = np.zeros(V3_RAYS_DIM, dtype=np.float32)

    bullets: list[tuple[float, int, float, float, float, float]] = []
    for idx, item in enumerate(_raw_items(
        (raw.get("projectiles") or {}).get("items")
        if isinstance(raw.get("projectiles"), dict) else raw.get("projectiles")
    )):
        try:
            dx = float(item.get("x", 0.0)) - px
            dy = float(item.get("y", 0.0)) - py
            vx = float(item.get("vx", 0.0))
            vy = float(item.get("vy", 0.0))
        except (TypeError, ValueError, AttributeError):
            continue
        bullets.append((math.hypot(dx, dy), idx, dx, dy, vx, vy))
    bullets.sort(key=lambda t: (t[0], t[1]))
    for slot, (dist, _idx, dx, dy, vx, vy) in enumerate(bullets[:V3_BULLET_SLOTS]):
        base = slot * V3_FEATURES_PER_SLOT
        out[base:base + V3_FEATURES_PER_SLOT] = (
            dx / V3_POS_SCALE,
            dy / V3_POS_SCALE,
            vx / V3_BULLET_VEL_SCALE,
            vy / V3_BULLET_VEL_SCALE,
            dist / V3_POS_SCALE,
        )

    enemies: list[tuple[float, int, float, float, float, float]] = []
    for idx, item in enumerate(_raw_enemies(raw)):
        try:
            dx = float(item.get("x", 0.0)) - px
            dy = float(item.get("y", 0.0)) - py
            vx = float(item.get("vx", 0.0))
            vy = float(item.get("vy", 0.0))
        except (TypeError, ValueError, AttributeError):
            continue
        enemies.append((math.hypot(dx, dy), idx, dx, dy, vx, vy))
    enemies.sort(key=lambda t: (t[0], t[1]))
    enemy_base = V3_BULLET_SLOTS * V3_FEATURES_PER_SLOT
    for slot, (dist, _idx, dx, dy, vx, vy) in enumerate(enemies[:V3_ENEMY_SLOTS]):
        base = enemy_base + slot * V3_FEATURES_PER_SLOT
        out[base:base + V3_FEATURES_PER_SLOT] = (
            dx / V3_POS_SCALE,
            dy / V3_POS_SCALE,
            vx / V3_ENEMY_VEL_SCALE,
            vy / V3_ENEMY_VEL_SCALE,
            dist / V3_POS_SCALE,
        )
    return np.clip(out, -1.0, 1.0)


def pack_obs_v3(raw: dict[str, Any]) -> dict[str, np.ndarray]:
    """ADR-075 obs v3 (relative-position observation, no player velocity)."""
    grid = np.nan_to_num(grid_obs_v3(raw), nan=0.0, posinf=1.0, neginf=0.0)
    scalars = np.nan_to_num(scalar_obs_v3(raw), nan=0.0, posinf=1.0, neginf=-1.0)
    rays = np.nan_to_num(ray_obs_v3(raw), nan=0.0, posinf=1.0, neginf=-1.0)
    return {
        "grid": grid.astype(np.float32, copy=False),
        "scalars": scalars.astype(np.float32, copy=False),
        "rays": rays.astype(np.float32, copy=False),
    }


# ---- ADR-081 obs v4: threat-forward features (single-frame part) ----

def bullet_eta(bx: float, by: float, bvx: float, bvy: float, bradius: float,
               px: float, py: float, pradius: float = V4_PLAYER_RADIUS) -> float:
    """Seconds until the bullet's collision circle reaches the player.

    Linear extrapolation along the line of sight (same idea as AiTerra
    FramesToReach and RuleBot._bullet_risk). Returns ``inf`` when the bullet is
    not approaching, 0.0 when already overlapping.
    """
    dx, dy = bx - px, by - py
    dist = math.hypot(dx, dy)
    if dist < 1e-6:
        return 0.0
    closing = -(bvx * dx + bvy * dy) / dist
    if closing <= 1e-6:
        return math.inf
    gap = max(0.0, dist - (bradius + pradius))
    return gap / closing


def v4_bullet_rows(raw: dict[str, Any], px: float, py: float,
                   dmg_ratio: float) -> list[tuple[float, int, float, float, float, float, float, float]]:
    """Bullet rows sorted by urgency descending (most lethal first).

    Each row: (urgency, idx, dx, dy, vx, vy, dist, threat). Sorting by urgency
    instead of distance keeps a fast distant bullet from being pushed out of
    the 12 slots (ADR-081 / AiTerra ProjJson rationale).
    """
    rows: list[tuple[float, int, float, float, float, float, float, float]] = []
    for idx, item in enumerate(_raw_items(
        (raw.get("projectiles") or {}).get("items")
        if isinstance(raw.get("projectiles"), dict) else raw.get("projectiles")
    )):
        try:
            bx = float(item.get("x", 0.0)); by = float(item.get("y", 0.0))
            vx = float(item.get("vx", 0.0)); vy = float(item.get("vy", 0.0))
            br = float(item.get("radius", 0.15))
        except (TypeError, ValueError, AttributeError):
            continue
        dx, dy = bx - px, by - py
        dist = math.hypot(dx, dy)
        eta = bullet_eta(bx, by, vx, vy, br, px, py)
        urgency = 0.0 if math.isinf(eta) else 1.0 / (1.0 + eta / V4_ETA_SCALE)
        threat = urgency * dmg_ratio
        rows.append((urgency, idx, dx, dy, vx, vy, dist, threat))
    rows.sort(key=lambda t: (-t[0], t[1]))
    return rows


def ray_obs_v4(raw: dict[str, Any], rows: list | None = None) -> np.ndarray:
    """12 bullets x 7 features + 4 enemies x 5 features = 104."""
    player = raw.get("player") or {}
    px = float(player.get("x", 0.0))
    py = float(player.get("y", 0.0))
    hp = max(float(player.get("hp", 0.0)), 0.1)
    dmg_ratio = min(V4_BULLET_DAMAGE / hp, 1.0)
    if rows is None:
        rows = v4_bullet_rows(raw, px, py, dmg_ratio)
    out = np.zeros(V4_RAYS_DIM, dtype=np.float32)
    for slot, (_u, _idx, dx, dy, vx, vy, dist, threat) in enumerate(rows[:V3_BULLET_SLOTS]):
        base = slot * V4_BULLET_FEATURES
        out[base:base + V4_BULLET_FEATURES] = (
            dx / V3_POS_SCALE, dy / V3_POS_SCALE,
            vx / V3_BULLET_VEL_SCALE, vy / V3_BULLET_VEL_SCALE,
            dist / V3_POS_SCALE, _u, threat,
        )
    enemies: list[tuple[float, int, float, float, float, float]] = []
    for idx, item in enumerate(_raw_enemies(raw)):
        try:
            ex = float(item.get("x", 0.0)); ey = float(item.get("y", 0.0))
            evx = float(item.get("vx", 0.0)); evy = float(item.get("vy", 0.0))
        except (TypeError, ValueError, AttributeError):
            continue
        dx, dy = ex - px, ey - py
        enemies.append((math.hypot(dx, dy), idx, dx, dy, evx, evy))
    enemies.sort(key=lambda t: (t[0], t[1]))
    enemy_base = V3_BULLET_SLOTS * V4_BULLET_FEATURES
    for slot, (dist, _idx, dx, dy, vx, vy) in enumerate(enemies[:V3_ENEMY_SLOTS]):
        base = enemy_base + slot * V3_FEATURES_PER_SLOT
        out[base:base + V3_FEATURES_PER_SLOT] = (
            dx / V3_POS_SCALE, dy / V3_POS_SCALE,
            vx / V3_ENEMY_VEL_SCALE, vy / V3_ENEMY_VEL_SCALE,
            dist / V3_POS_SCALE,
        )
    return np.clip(out, -1.0, 1.0)


def scalar_obs_v4(raw: dict[str, Any], rows: list | None = None) -> np.ndarray:
    """v3's 16 scalars + 3 single-frame threat scalars (-> 19).

    The remaining 4 (hp_loss, hot_dx, hot_dy, hot_freshness) are appended by
    ThreatTracker so they can use cross-frame history; see threat.py.
    """
    base = scalar_obs_v3(raw)
    player = raw.get("player") or {}
    px = float(player.get("x", 0.0)); py = float(player.get("y", 0.0))
    hp = max(float(player.get("hp", 0.0)), 0.1)
    dmg_ratio = min(V4_BULLET_DAMAGE / hp, 1.0)
    if rows is None:
        rows = v4_bullet_rows(raw, px, py, dmg_ratio)
    max_urgency = max((r[0] for r in rows), default=0.0)
    max_threat = max((r[7] for r in rows), default=0.0)
    extra = np.asarray([max_urgency, max_threat, dmg_ratio], dtype=np.float32)
    return np.concatenate([base, np.clip(extra, -1.0, 1.0)]).astype(np.float32)


def pack_obs_v4(raw: dict[str, Any]) -> dict[str, np.ndarray]:
    """ADR-081 obs v4 single-frame output (grid/scalars 19/rays 104)."""
    grid = np.nan_to_num(grid_obs_v3(raw), nan=0.0, posinf=1.0, neginf=0.0)
    player = raw.get("player") or {}
    px = float(player.get("x", 0.0)); py = float(player.get("y", 0.0))
    hp = max(float(player.get("hp", 0.0)), 0.1)
    rows = v4_bullet_rows(raw, px, py, min(V4_BULLET_DAMAGE / hp, 1.0))
    scalars = np.nan_to_num(scalar_obs_v4(raw, rows), nan=0.0, posinf=1.0, neginf=-1.0)
    rays = np.nan_to_num(ray_obs_v4(raw, rows), nan=0.0, posinf=1.0, neginf=-1.0)
    return {
        "grid": grid.astype(np.float32, copy=False),
        "scalars": scalars.astype(np.float32, copy=False),
        "rays": rays.astype(np.float32, copy=False),
    }


# ---- ADR-082 obs v4.1: enemy threat-forward (single-frame part) ----

def entity_damage(item: Any, default: float = V4_BULLET_DAMAGE) -> float:
    """Per-entity damage for the threat proxy.

    ADR-082 user decision: fixed 0.5 HP口径, but reserve an explicit ``damage``
    field so a future 1.0-damage special projectile can be expressed without
    touching C#. Current replay items carry no ``damage`` field, so this always
    returns 0.5 in the current training set (no new damage rule involved).
    """
    if isinstance(item, dict) and "damage" in item:
        try:
            value = float(item["damage"])
        except (TypeError, ValueError):
            return default
        return value if math.isfinite(value) and value > 0 else default
    return default


def enemy_eta(ex: float, ey: float, evx: float, evy: float,
              px: float, py: float, eradius: float = V4_ENEMY_RADIUS) -> float:
    """Seconds until an enemy's contact circle reaches the player.

    Reuses the bullet_eta linear-extrapolation idea (ADR-081). ``inf`` when the
    enemy is not approaching; 0 when already overlapping.
    """
    return bullet_eta(ex, ey, evx, evy, eradius, px, py)


def v4_1_enemy_rows(raw: dict[str, Any], px: float, py: float,
                    hp: float) -> list[tuple[float, int, float, float, float, float, float, float]]:
    """Enemy rows sorted by urgency descending.

    Each row: (urgency, idx, dx, dy, vx, vy, dist, threat). Same shape as
    v4_bullet_rows so the two entity groups share one pack loop.
    """
    rows: list[tuple[float, int, float, float, float, float, float, float]] = []
    for idx, item in enumerate(_raw_enemies(raw)):
        try:
            ex = float(item.get("x", 0.0)); ey = float(item.get("y", 0.0))
            evx = float(item.get("vx", 0.0)); evy = float(item.get("vy", 0.0))
        except (TypeError, ValueError, AttributeError):
            continue
        dx, dy = ex - px, ey - py
        dist = math.hypot(dx, dy)
        eta = enemy_eta(ex, ey, evx, evy, px, py)
        urgency = 0.0 if math.isinf(eta) else 1.0 / (1.0 + eta / V4_ETA_SCALE)
        ratio = min(entity_damage(item) / max(hp, 0.1), 1.0)
        rows.append((urgency, idx, dx, dy, evx, evy, dist, urgency * ratio))
    rows.sort(key=lambda t: (-t[0], t[1]))
    return rows


def ray_obs_v4_1(raw: dict[str, Any],
                 bullet_rows: list | None = None,
                 enemy_rows: list | None = None) -> np.ndarray:
    """12 bullets x 7 + 4 enemies x 7 = 112 threat-forward rays."""
    player = raw.get("player") or {}
    px = float(player.get("x", 0.0)); py = float(player.get("y", 0.0))
    hp = max(float(player.get("hp", 0.0)), 0.1)
    if bullet_rows is None:
        bullet_rows = v4_bullet_rows(raw, px, py, min(V4_BULLET_DAMAGE / hp, 1.0))
    if enemy_rows is None:
        enemy_rows = v4_1_enemy_rows(raw, px, py, hp)
    out = np.zeros(V4_1_RAYS_DIM, dtype=np.float32)
    for slot, (_u, _idx, dx, dy, vx, vy, dist, threat) in enumerate(bullet_rows[:V3_BULLET_SLOTS]):
        base = slot * V4_BULLET_FEATURES
        out[base:base + V4_BULLET_FEATURES] = (
            dx / V3_POS_SCALE, dy / V3_POS_SCALE,
            vx / V3_BULLET_VEL_SCALE, vy / V3_BULLET_VEL_SCALE,
            dist / V3_POS_SCALE, _u, threat,
        )
    enemy_base = V3_BULLET_SLOTS * V4_BULLET_FEATURES
    for slot, (urgency, _idx, dx, dy, vx, vy, dist, threat) in enumerate(enemy_rows[:V3_ENEMY_SLOTS]):
        base = enemy_base + slot * V4_ENEMY_FEATURES
        out[base:base + V4_ENEMY_FEATURES] = (
            dx / V3_POS_SCALE, dy / V3_POS_SCALE,
            vx / V3_ENEMY_VEL_SCALE, vy / V3_ENEMY_VEL_SCALE,
            dist / V3_POS_SCALE, urgency, threat,
        )
    return np.clip(out, -1.0, 1.0)


def pack_obs_v4_1(raw: dict[str, Any]) -> dict[str, np.ndarray]:
    """ADR-082 obs v4.1 single-frame output (grid/scalars 19/rays 112)."""
    grid = np.nan_to_num(grid_obs_v3(raw), nan=0.0, posinf=1.0, neginf=0.0)
    player = raw.get("player") or {}
    px = float(player.get("x", 0.0)); py = float(player.get("y", 0.0))
    hp = max(float(player.get("hp", 0.0)), 0.1)
    dmg_ratio = min(V4_BULLET_DAMAGE / hp, 1.0)
    rows = v4_bullet_rows(raw, px, py, dmg_ratio)
    scalars = np.nan_to_num(scalar_obs_v4(raw, rows), nan=0.0, posinf=1.0, neginf=-1.0)
    rays = np.nan_to_num(ray_obs_v4_1(raw, rows), nan=0.0, posinf=1.0, neginf=-1.0)
    return {
        "grid": grid.astype(np.float32, copy=False),
        "scalars": scalars.astype(np.float32, copy=False),
        "rays": rays.astype(np.float32, copy=False),
    }


def pack_obs(raw: dict[str, Any], version: str = "v2") -> dict[str, np.ndarray]:
    """Pack the Dict obs for the requested schema version (ADR-075)."""
    if version == "v3":
        return pack_obs_v3(raw)
    if version == "v4":
        return pack_obs_v4(raw)
    if version == "v4.1":
        return pack_obs_v4_1(raw)
    if version in ("v2", None):
        return pack_obs_v2(raw)
    raise ValueError(f"unknown obs version: {version!r}")


def near_miss_count(raw: dict[str, Any], radius: float = NEAR_MISS_RADIUS) -> int:
    player = raw.get("player") or {}
    items = (raw.get("projectiles") or {}).get("items") or []
    px = float(player.get("x", 0.0))
    py = float(player.get("y", 0.0))
    count = 0
    for item in items:
        dx = float(item.get("x", 0.0)) - px
        dy = float(item.get("y", 0.0)) - py
        if math.hypot(dx, dy) <= radius:
            count += 1
    return count
