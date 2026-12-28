"""Local terrain geometry from engine wall boxes and pit cells (ADR-221).

Works in room-local coordinates for the player reference point (player.x, player.y).
A position is walkable iff the player's PlayerCollider box placed at that position does
not intersect the interior of any wall box or pit cell. No fixed 20x20 assumptions.
"""
import numpy as np

from .course_survival import OFFSETS, TIMES_ALL

PLAYER_COLLIDER_LAYER = 1  # CollisionLayer.PlayerCollider (wall-collision box)
PILOT_OFFSETS = (-0.4375, -0.625, 0.4375, -0.375)  # dx0, dy0, dx1, dy1 relative to (player.x, player.y)
EPS = 1e-9
SLIDE_EPS = 1e-6
GRID_RADIUS = 6.0
GRID_STEP = 0.25


def player_offsets(raw):
    """PlayerCollider extents relative to (player.x, player.y), read from observation if present.

    Falls back to the measured Pilot offsets when body boxes are absent (e.g. older replays).
    """
    p = raw.get("player", {})
    boxes = [b for b in (p.get("body") or [])
             if isinstance(b, dict) and b.get("enabled") and not b.get("trigger")
             and b.get("layer") == PLAYER_COLLIDER_LAYER]
    if not boxes or p.get("x") is None or p.get("y") is None:
        return PILOT_OFFSETS
    px, py = float(p["x"]), float(p["y"])
    out = (min(b["min"][0] - px for b in boxes), min(b["min"][1] - py for b in boxes),
           max(b["min"][0] + b["size"][0] - px for b in boxes),
           max(b["min"][1] + b["size"][1] - py for b in boxes))
    if not all(np.isfinite(out)) or out[0] >= out[2] or out[1] >= out[3]:
        raise ValueError("invalid PlayerCollider offsets")
    return tuple(float(v) for v in out)


class Terrain:
    """Expanded blocking boxes and walk helpers for one observation's local terrain."""

    def __init__(self, wall_boxes, pits=(), offsets=PILOT_OFFSETS, room_center=(10.0, 10.0)):
        arr = np.asarray(list(wall_boxes), dtype=float).reshape(-1, 4)
        if len(arr) and (not np.isfinite(arr).all() or (arr[:, 2:] <= 0).any()):
            raise ValueError("invalid wall boxes")
        dx0, dy0, dx1, dy1 = offsets
        # Expanded box [ex0, ey0, ex1, ey1] is the set of player positions that overlap the box.
        ex0 = list(arr[:, 0] - dx1) if len(arr) else []
        ey0 = list(arr[:, 1] - dy1) if len(arr) else []
        ex1 = list(arr[:, 0] + arr[:, 2] - dx0) if len(arr) else []
        ey1 = list(arr[:, 1] + arr[:, 3] - dy0) if len(arr) else []
        self.pit_count = int(len(list(pits)))
        pit_list = list(pits)
        for p in pit_list:
            if len(p) != 2:
                raise ValueError("invalid pit cell")
            px, py = float(p[0]), float(p[1])
            ex0.append(px - dx1)
            ey0.append(py - dy1)
            ex1.append(px + 1.0 - dx0)
            ey1.append(py + 1.0 - dy0)
        self.ex0 = np.asarray(ex0, dtype=float)
        self.ey0 = np.asarray(ey0, dtype=float)
        self.ex1 = np.asarray(ex1, dtype=float)
        self.ey1 = np.asarray(ey1, dtype=float)
        self.offsets = tuple(float(v) for v in offsets)
        self.room_center = (float(room_center[0]), float(room_center[1]))

    @classmethod
    def from_raw(cls, raw):
        room = raw["room"]
        if room.get("wall_boxes") is None or room.get("pits") is None:
            raise ValueError("observation lacks terrain fields; reset with terrain_probe=1")
        dims = room.get("dims_x"), room.get("dims_y")
        if not dims[0] or not dims[1] or dims[0] <= 0 or dims[1] <= 0:
            raise ValueError("missing or invalid room dimensions")
        return cls(room["wall_boxes"], room["pits"], player_offsets(raw), (dims[0] / 2.0, dims[1] / 2.0))

    def point_free(self, p):
        """True where player position p is outside the interior of all expanded boxes."""
        p = np.asarray(p, dtype=float)
        px, py = p[..., 0][..., None], p[..., 1][..., None]
        hit = ((px > self.ex0 + EPS) & (px < self.ex1 - EPS) &
               (py > self.ey0 + EPS) & (py < self.ey1 - EPS))
        return ~hit.any(axis=-1)

    def _first_hit(self, a, b):
        """Earliest fraction u in [0, 1) where segment a->b enters a box interior.

        a, b have shape (..., 2). Returns (u, hit) with u = 1.0 where no hit.
        """
        a = np.asarray(a, dtype=float)
        b = np.asarray(b, dtype=float)
        ax, ay = a[..., 0][..., None], a[..., 1][..., None]
        dx = (b[..., 0] - a[..., 0])[..., None]
        dy = (b[..., 1] - a[..., 1])[..., None]

        def slab(start, d, lo, hi):
            moving = np.abs(d) > 1e-12
            den = np.where(moving, d, 1.0)
            t0 = (lo - start) / den
            t1 = (hi - start) / den
            t0, t1 = np.minimum(t0, t1), np.maximum(t0, t1)
            inside = (start > lo) & (start < hi)
            t0 = np.where(moving, t0, np.where(inside, -np.inf, np.inf))
            t1 = np.where(moving, t1, np.where(inside, np.inf, -np.inf))
            return t0, t1

        tx0, tx1 = slab(ax, dx, self.ex0, self.ex1)
        ty0, ty1 = slab(ay, dy, self.ey0, self.ey1)
        u_enter = np.maximum(tx0, ty0)
        u_leave = np.minimum(tx1, ty1)
        hit = (u_enter < u_leave) & (u_leave > 1e-7) & (u_enter < 1.0)
        u = np.where(hit, np.clip(u_enter, 0.0, 1.0), np.inf).min(axis=-1)
        any_hit = np.isfinite(u)
        return np.where(any_hit, u, 1.0), any_hit

    def segment_clear(self, a, b):
        """True when the straight segment a->b does not enter any blocking interior."""
        _, hit = self._first_hit(a, b)
        return ~hit

    def advance(self, p, target):
        """One walk interval toward target with slide order: full, horizontal, vertical.

        Vectorized over leading dimension. Returns (new_p, obstructed, stuck).
        `stuck` means all three slide candidates were immobile.
        """
        p = np.asarray(p, dtype=float)
        single = p.ndim == 1
        if single:
            p = p[None, :]
        target = np.broadcast_to(np.asarray(target, dtype=float), p.shape)
        u, hit = self._first_hit(p, target)
        pc = p + np.clip(u - 1e-7, 0.0, 1.0)[:, None] * (target - p)
        cur = np.where(hit[:, None], pc, target)
        obstructed = hit.copy()
        stuck = np.zeros(len(p), dtype=bool)

        candidates = (target, np.stack((target[:, 0], pc[:, 1]), axis=-1),
                      np.stack((pc[:, 0], target[:, 1]), axis=-1))
        accepted = ~hit
        for q in candidates:
            todo = ~accepted
            if not todo.any():
                break
            idx = np.where(todo)[0]
            u2, _ = self._first_hit(pc[idx], q[idx])
            m = pc[idx] + np.clip(u2 - 1e-7, 0.0, 1.0)[:, None] * (q[idx] - pc[idx])
            moved = np.linalg.norm(m - pc[idx], axis=-1) > SLIDE_EPS
            take = idx[moved]
            cur[take] = m[moved]
            accepted[take] = True
        stuck = ~accepted
        if single:
            return cur[0], bool(obstructed[0]), bool(stuck[0])
        return cur, obstructed, stuck

    def walk(self, pos, targets=None):
        """Positions at TIMES_ALL for all 17 actions following OFFSETS from local start pos.

        Once an action is stuck (all three slide candidates blocked), it stays at that point.
        Returns absolute room-local coordinates of shape (17, len(TIMES_ALL), 2).
        """
        pos = np.asarray(pos, dtype=float)
        if targets is None:
            targets = pos[None, :] + OFFSETS
        n = targets.shape[0]
        path = np.empty(targets.shape, dtype=float)
        cur = np.broadcast_to(pos, (n, 2)).copy()
        stuck = np.zeros(n, dtype=bool)
        path[:, 0] = pos
        for k in range(1, targets.shape[1]):
            active = np.where(~stuck)[0]
            if len(active):
                nxt, _, now_stuck = self.advance(cur[active], targets[active, k])
                cur[active] = nxt
                stuck[active] |= now_stuck
            path[:, k] = cur
        return path

    def wall_distance(self, p):
        """Distance from player position p to the nearest blocking boundary (0 if inside)."""
        p = np.asarray(p, dtype=float)
        px, py = p[..., 0][..., None], p[..., 1][..., None]
        dx = np.maximum(np.maximum(self.ex0 - px, px - self.ex1), 0.0)
        dy = np.maximum(np.maximum(self.ey0 - py, py - self.ey1), 0.0)
        d = np.hypot(dx, dy).min(axis=-1) if len(self.ex0) else np.full(p.shape[:-1], 100.0)
        return np.minimum(d, 100.0)

    def exits(self, end_local, direction8, length):
        """Boolean (17, 8) mask of which straight short steps from end_local avoid terrain.

        end_local has shape (17, 2) (absolute room-local positions). direction8 is (8, 2).
        """
        end_local = np.asarray(end_local, dtype=float)
        q = end_local[:, None, :] + direction8[None, :, :] * length
        a = np.broadcast_to(end_local[:, None, :], q.shape).reshape(-1, 2)
        b = q.reshape(-1, 2)
        clear = self.segment_clear(a, b).reshape(len(end_local), 8)
        return clear

    def occupancy(self, center_local):
        """49x49 occupancy grid (0.25 cell resolution, +/-6 cells around center_local).

        A grid cell is blocked if its square overlaps any expanded wall/pit box.
        Provided for inspection and tests; feature distances use exact box geometry.
        """
        axis = np.arange(-GRID_RADIUS, GRID_RADIUS + 1e-6, GRID_STEP)
        xs = center_local[0] + axis
        ys = center_local[1] + axis
        xx, yy = np.meshgrid(xs, ys)  # shape (49, 49), last axis x, second-to-last y
        hit = np.zeros(xx.shape, dtype=bool)
        half = GRID_STEP / 2.0
        for ex0, ey0, ex1, ey1 in zip(self.ex0, self.ey0, self.ex1, self.ey1):
            hit |= (xx + half > ex0) & (xx - half < ex1) & (yy + half > ey0) & (yy - half < ey1)
        return hit
