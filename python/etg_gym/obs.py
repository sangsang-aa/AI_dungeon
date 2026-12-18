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
OBS_VERSIONS = ("v2", "v3")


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


def pack_obs(raw: dict[str, Any], version: str = "v2") -> dict[str, np.ndarray]:
    """Pack the Dict obs for the requested schema version (ADR-075)."""
    if version == "v3":
        return pack_obs_v3(raw)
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
