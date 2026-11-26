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


def pack_obs(raw: dict[str, Any]) -> dict[str, np.ndarray]:
    """Pack the frozen Dict obs, guaranteeing every value is finite.

    ADR-036 keeps a last-resort guard here even though C# serializes NaN as
    0.000 and ``EtgGymEnv`` sanitizes raw payloads at the IPC boundary.
    """
    grid = np.nan_to_num(grid_obs(raw), nan=0.0, posinf=1.0, neginf=0.0)
    scalars = np.nan_to_num(scalar_obs(raw), nan=0.0, posinf=1.0, neginf=-1.0)
    rays = np.nan_to_num(ray_obs(raw), nan=0.0, posinf=1.0, neginf=-1.0)
    return {
        "grid": grid.astype(np.float32, copy=False),
        "scalars": scalars.astype(np.float32, copy=False),
        "rays": rays.astype(np.float32, copy=False),
    }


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
