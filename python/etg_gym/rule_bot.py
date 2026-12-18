"""ADR-071 deterministic rule/heuristic survival bot (move-only, no roll).

Pure function over the live raw-obs dict (same schema consumed by the C#
plugin). No TCP, no torch, no obs/reward/action-space changes. It is an
independent lower-bound policy for the fixed arena:

- candidate destinations: the 8 Dir8 moves plus idle (0) at ``STEP_LOOKAHEAD``;
- directions whose destination cell or one-cell look-ahead hits a wall are
  rejected (reuses the ADR-039/060 geometry helpers);
- bullet risk: each enemy projectile is propagated linearly over
  ``BULLET_HORIZON`` and scored by its peak proximity to the candidate point
  inside ``DANGER_RADIUS`` (time-discounted);
- enemy risk: proximity to enemies (current + 0.4 s extrapolation);
- wall risk: quadratic penalty below ``WALL_SAFE_DIST`` clearance;
- small centre bias, idle penalty and previous-move hysteresis for stability.

Everything is deterministic: the same raw obs + prev_move returns the same
Dir8 move. The bot is only a baseline / potential demonstration source; it is
not distilled into BC here.
"""

from __future__ import annotations

import math
from typing import Any

from .wrappers import (
    DIR8_VECTORS,
    _enemy_items,
    _move_hits_wall,
    _player_xy,
    _projectile_items,
    _room_center,
    _wall_cells,
)

# Candidate destination ~ one 15 Hz tick of movement (~0.4-0.6 m).
STEP_LOOKAHEAD = 0.6
# Bullet danger model.
DANGER_RADIUS = 0.80
BULLET_HORIZON = 0.90
BULLET_DT = 0.10
# Enemy contact avoidance.
ENEMY_AVOID = 1.30
ENEMY_HORIZON = 0.40
# Wall clearance preference.
WALL_SAFE_DIST = 1.60
# Score weights (all additive; larger score = better).
W_BULLET = 2.5
W_ENEMY = 1.2
W_WALL = 1.8
W_IDLE = 0.12
W_CENTER = 0.15
W_KEEP_DIR = 0.04


class RuleBot:
    """Deterministic survival bot for the canonical fixed arena."""

    def __init__(self) -> None:
        self.prev_move = 0
        self._cells_key: tuple[Any, ...] | None = None
        self._cells: list[tuple[int, int]] = []
        self._cells_set: set[tuple[int, int]] = set()

    def reset(self) -> None:
        self.prev_move = 0

    # -- wall geometry cache (room is static inside one episode) -------------
    def _walls(self, raw: dict[str, Any]) -> tuple[list[tuple[int, int]], set[tuple[int, int]]]:
        room = raw.get("room") or {}
        key = (
            int(room.get("base_x", 0)),
            int(room.get("base_y", 0)),
            int(room.get("dims_x", 0)),
            int(room.get("dims_y", 0)),
            len(room.get("walls") or []),
        )
        if key != self._cells_key:
            cells = sorted(_wall_cells(raw))
            self._cells_key = key
            self._cells = cells
            self._cells_set = set(cells)
        return self._cells, self._cells_set

    @staticmethod
    def _wall_clearance(cells: list[tuple[int, int]], tx: float, ty: float) -> float:
        best = math.inf
        for cx, cy in cells:
            dx = max(0.0, abs(tx - cx) - 0.5)
            dy = max(0.0, abs(ty - cy) - 0.5)
            d = math.hypot(dx, dy)
            if d < best:
                best = d
                if best <= 0.0:
                    return 0.0
        return 0.0 if math.isinf(best) else best

    @staticmethod
    def _bullet_risk(raw: dict[str, Any], tx: float, ty: float) -> float:
        risk = 0.0
        steps = int(round(BULLET_HORIZON / BULLET_DT))
        for bullet in _projectile_items(raw):
            try:
                bx = float(bullet["x"])
                by = float(bullet["y"])
                bvx = float(bullet.get("vx", 0.0))
                bvy = float(bullet.get("vy", 0.0))
            except (KeyError, TypeError, ValueError):
                continue
            if abs(bx - tx) > DANGER_RADIUS + abs(bvx) * BULLET_HORIZON + 0.5:
                continue
            if abs(by - ty) > DANGER_RADIUS + abs(bvy) * BULLET_HORIZON + 0.5:
                continue
            peak = 0.0
            for k in range(steps + 1):
                tau = k * BULLET_DT
                px = bx + bvx * tau
                py = by + bvy * tau
                dist = math.hypot(tx - px, ty - py)
                if dist < DANGER_RADIUS:
                    proximity = 1.0 - dist / DANGER_RADIUS
                    urgency = 1.0 - 0.5 * (tau / BULLET_HORIZON)
                    peak = max(peak, proximity * urgency)
            risk += peak
        return risk

    @staticmethod
    def _enemy_risk(raw: dict[str, Any], tx: float, ty: float) -> float:
        risk = 0.0
        for enemy in _enemy_items(raw):
            try:
                ex = float(enemy["x"])
                ey = float(enemy["y"])
                evx = float(enemy.get("vx", 0.0))
                evy = float(enemy.get("vy", 0.0))
            except (KeyError, TypeError, ValueError):
                continue
            for tau in (0.0, ENEMY_HORIZON):
                px = ex + evx * tau
                py = ey + evy * tau
                dist = math.hypot(tx - px, ty - py)
                if dist < ENEMY_AVOID:
                    weight = 1.0 if tau == 0.0 else 0.6
                    risk += weight * (1.0 - dist / ENEMY_AVOID)
        return risk

    def score_moves(self, raw: dict[str, Any]) -> list[dict[str, Any]]:
        pos = _player_xy(raw)
        center = _room_center(raw)
        if pos is None:
            return []
        cells, cells_set = self._walls(raw)
        px, py = pos
        if center is not None:
            cx, cy = center
            dxc, dyc = cx - px, cy - py
            norm = math.hypot(dxc, dyc)
        else:
            dxc = dyc = norm = 0.0

        candidates: list[dict[str, Any]] = []
        for move in range(9):
            if move == 0:
                vx = vy = 0.0
            else:
                vx, vy = DIR8_VECTORS[move]
            tx = px + vx * STEP_LOOKAHEAD
            ty = py + vy * STEP_LOOKAHEAD
            if move != 0:
                if _move_hits_wall(raw, move):
                    continue
                # Destination point must not sit inside a wall cell either.
                if (int(math.floor(tx)), int(math.floor(ty))) in cells_set:
                    continue
            bullet = self._bullet_risk(raw, tx, ty)
            enemy = self._enemy_risk(raw, tx, ty)
            clearance = self._wall_clearance(cells, tx, ty)
            wall_penalty = (
                max(0.0, (WALL_SAFE_DIST - clearance) / WALL_SAFE_DIST) ** 2
                if cells else 0.0
            )
            inward = ((vx * dxc + vy * dyc) / norm) if norm > 1e-6 else 0.0
            score = (
                -W_BULLET * bullet
                - W_ENEMY * enemy
                - W_WALL * wall_penalty
                + W_CENTER * inward
            )
            if move == 0:
                score -= W_IDLE
            if move != 0 and move == self.prev_move:
                score += W_KEEP_DIR
            candidates.append({
                "move": move,
                "score": score,
                "bullet_risk": round(bullet, 4),
                "enemy_risk": round(enemy, 4),
                "wall_clearance": round(clearance, 3) if cells else None,
                "inward": round(inward, 4),
            })
        return candidates

    def select(self, raw: dict[str, Any] | None) -> int:
        if not raw:
            self.prev_move = 0
            return 0
        candidates = self.score_moves(raw)
        if not candidates:
            self.prev_move = 0
            return 0
        # Highest score; lower move index wins ties (deterministic).
        best = max(candidates, key=lambda c: (c["score"], -c["move"]))
        move = int(best["move"])
        self.prev_move = move
        return move


def select_move(raw: dict[str, Any] | None, prev_move: int = 0) -> int:
    """Convenience wrapper for one-shot calls (stateless across calls)."""
    bot = RuleBot()
    bot.prev_move = int(prev_move)
    return bot.select(raw)
