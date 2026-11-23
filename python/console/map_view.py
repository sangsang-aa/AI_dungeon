"""P2 dot-map projection.

Single source of truth for the 64x64 dot map: every coordinate formula lives in
``etg_gym.obs.grid_obs``; this module only adapts the compact telemetry payload
to the raw-obs shape that function expects and exposes boolean masks for the
renderer. There is deliberately no second projection implementation here.

The renderer keeps player/wall/enemy/bullet colours in one place and draws the
player trail from world coordinates using the same ``world_to_cell`` helper.
"""

from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np

from etg_gym import obs

GRID_SIZE = obs.GRID_SIZE  # 64
GRID_HALF = obs.GRID_HALF  # 8.0 m
GRID_RES = obs.GRID_RES    # 0.25 m per cell
TRAIL_MAX = 100

# Colours (RGB); kept here so the masks and the renderer stay in sync.
COL_BG = (16, 18, 24)
COL_WALL = (90, 94, 104)
COL_ENEMY = (214, 74, 74)
COL_BULLET = (222, 190, 70)
COL_PLAYER = (70, 206, 206)
COL_TRAIL = (70, 206, 206)
COL_GRID = (34, 38, 46)


def world_to_cell(px: float, py: float, wx: float, wy: float) -> tuple[int, int]:
    """The one and only world->cell formula (gx, gy), matching obs.grid_obs."""
    gx = int(math.floor((wx - px) / GRID_RES + GRID_SIZE / 2.0))
    gy = int(math.floor((wy - py) / GRID_RES + GRID_SIZE / 2.0))
    return gx, gy


def payload_to_raw(payload: dict[str, Any]) -> dict[str, Any]:
    """Map the compact telemetry payload to the raw obs shape grid_obs expects.

    Telemetry flattens ``room.enemies`` to top-level ``enemies`` and
    ``projectiles.items`` to a top-level list; restore both without copying the
    rest of the payload.
    """
    return {
        "player": payload.get("player") or {},
        "room": {**(payload.get("room") or {}),
                 "enemies": payload.get("enemies") or []},
        "projectiles": {"items": payload.get("projectiles") or []},
    }


def project_cells(payload: dict[str, Any]) -> dict[str, np.ndarray]:
    """Return four 64x64 boolean masks by delegating to obs.grid_obs."""
    grid = obs.grid_obs(payload_to_raw(payload))
    return {
        "wall": grid[0] > 0,
        "enemy": grid[1] > 0,
        "bullet": grid[2] > 0,
        "player": grid[6] > 0,
    }


def cell_counts(payload: dict[str, Any]) -> dict[str, int]:
    """Convenience for offline checks: number of lit cells per channel."""
    masks = project_cells(payload)
    return {name: int(mask.sum()) for name, mask in masks.items()}


def draw_map(
    surface: Any,
    rect: tuple[int, int, int, int],
    payload: dict[str, Any],
    trail: Iterable[tuple[float, float]] = (),
) -> None:
    """Draw the 512x512 dot map plus world-space trail onto a Pygame surface.

    ``rect`` is (left, top, width, height) in window pixels; the 64x64 grid is
    scaled to fill it. ``screen_y = 63 - gy`` so world +Y points up.
    """
    import pygame  # lazy: offline/headless projection tests never create a window

    x0, y0, width, height = rect
    cell_w = width / GRID_SIZE
    cell_h = height / GRID_SIZE
    masks = project_cells(payload)
    player = payload.get("player") or {}
    px = float(player.get("x", 0.0))
    py = float(player.get("y", 0.0))

    surface.fill(COL_BG, pygame.Rect(x0, y0, width, height))
    for gy in range(GRID_SIZE):
        sy = y0 + (GRID_SIZE - 1 - gy) * cell_h
        for gx in range(GRID_SIZE):
            colour = None
            if masks["wall"][gy, gx]:
                colour = COL_WALL
            elif masks["enemy"][gy, gx]:
                colour = COL_ENEMY
            elif masks["bullet"][gy, gx]:
                colour = COL_BULLET
            elif masks["player"][gy, gx]:
                colour = COL_PLAYER
            if colour is not None:
                pygame.draw.rect(
                    surface, colour,
                    pygame.Rect(x0 + gx * cell_w, sy, math.ceil(cell_w), math.ceil(cell_h)),
                )

    # Trail: oldest -> newest, alpha 0 -> 255, using the SAME world_to_cell.
    pts = list(trail)[-TRAIL_MAX:]
    n = len(pts)
    for i, (wx, wy) in enumerate(pts):
        gx, gy = world_to_cell(px, py, wx, wy)
        if not (0 <= gx < GRID_SIZE and 0 <= gy < GRID_SIZE):
            continue
        sy = y0 + (GRID_SIZE - 1 - gy) * cell_h
        alpha = int(255 * (i + 1) / max(n, 1))
        colour = tuple(min(255, c * alpha // 255 + COL_BG[k] * (255 - alpha) // 255)
                       for k, c in enumerate(COL_TRAIL))
        pygame.draw.rect(
            surface, colour,
            pygame.Rect(x0 + gx * cell_w, sy, max(2, math.ceil(cell_w)), max(2, math.ceil(cell_h))),
        )
