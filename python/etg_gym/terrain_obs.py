"""Terrain-based observation version `survival-terrain-v1` (ADR-221).

Keeps the exact layout and column order of scripts/adr210_init.Net.pack:
  geom (14) + course candidate z (16) + gun (15 per enemy) + body (19 per enemy)
so n enemies give 30 + 34n columns (132 for n=3, 166 for n=4, 200 for n=5).
Old modules and weights are untouched. Only the 61 rectangle-clipped columns and
6 constant-dependent columns change source; the other 65 columns (at n=3) are identical.
"""
import numpy as np
import torch

from .attack_obs import FIELDS as GUN_FIELDS
from .attack_obs import SCALE, SAMPLES, _gun
from .body_collision import _pairs, segments
from .body_obs import FIELDS as BODY_FIELDS, _history
from .course_survival import DIR, LENGTHS, OFFSETS, ROLL, TIMES_ALL, WIDTH
from .ipc import check_shot_velocity
from .mpc import DT, RADIUS, SPEED
from .terrain import Terrain

VERSION = "survival-terrain-v1"
BODY_VERSION = 1
Z_WIDTH = 16
GEOM_WIDTH = WIDTH  # 14
BODY_N = len(BODY_FIELDS)  # 19
GUN_N = len(GUN_FIELDS)  # 15
DURATION_INDEX = int(np.searchsorted(TIMES_ALL, 0.722))
assert abs(TIMES_ALL[DURATION_INDEX] - 0.722) < 1e-9


def layout(n):
    """(geom, z, gun, body, total) offsets in the packed row for n enemies."""
    gun0 = GEOM_WIDTH + Z_WIDTH
    body0 = gun0 + n * GUN_N
    return 0, GEOM_WIDTH, gun0, body0, body0 + n * BODY_N


def project(raw, terrain=None):
    """Same context vector and 14 geometry columns, with terrain walk paths."""
    check_shot_velocity(raw, 1)
    p, room = raw["player"], raw["room"]
    shots, enemies = raw["projectiles"]["items"], room["enemies"]
    if len(shots) != raw["projectiles"]["count"]:
        raise ValueError("incomplete shot list")
    if terrain is None:
        terrain = Terrain.from_raw(raw)
    base = np.array([room["base_x"], room["base_y"]], dtype=float)
    pos = np.array([p["x"], p["y"]], dtype=float) - base
    path = terrain.walk(pos)

    def bodies(items):
        return np.array([[o[k] for k in ("x", "y", "vx", "vy", "radius")] for o in items], dtype=float)

    def swept(items):
        b = bodies(items)
        delta = path[:, :, None, :] - (b[None, None, :, :2] - base + TIMES_ALL[None, :, None, None] * b[None, None, :, 2:4])
        r, v = delta[:, :-1], np.diff(delta, axis=1)
        frac = np.clip(-np.einsum("...i,...i->...", r, v) / np.maximum(1e-12, np.einsum("...i,...i->...", v, v)), 0, 1)
        sep = np.linalg.norm(r + frac[..., None] * v, axis=-1) - b[:, 4] - 0.35
        return sep.min(axis=2)

    enemy = swept(enemies) if enemies else np.full((17, len(TIMES_ALL)), 10.0)
    bullet = swept(shots) if shots else np.full((17, len(TIMES_ALL)), 10.0)
    context = np.zeros(11, np.float32)
    context[7] = p["hp"] < 3
    if shots:
        b = bodies(shots)
        xy = b[:, :2] - base - pos
        i = np.argmin(np.linalg.norm(xy, axis=1))
        speed = np.linalg.norm(b[i, 2:4])
        if speed > 1e-5:
            n = -b[i, 2:4] / speed
            offset = xy[:, 0] * n[1] - xy[:, 1] * n[0]
            context[2:6] = *n, xy[i] @ n, abs(offset[i])
            context[8:] = speed / 5, min(3, (-offset[offset <= 0]).min(initial=3)) / 3, min(3, offset[offset >= 0].min(initial=3)) / 3
    early = bullet[:, :2].min(1)
    mid = bullet[:, 2:9].min(1)
    late = bullet[:, 9:20].min(1)
    after = bullet[:, 20:].min(1)
    danger = np.minimum(np.minimum(early, late), np.where(ROLL, 10.0, mid))
    near = enemy[:, :20].min(1)
    landing = enemy[:, 19:].min(1)
    wall = terrain.wall_distance(path[:, 20])
    lost = np.maximum(0, LENGTHS[:, 20] * np.linalg.norm(DIR, axis=1) - np.linalg.norm(path[:, 20] - pos, axis=1))
    center = np.asarray(terrain.room_center, dtype=float)
    geom = np.column_stack((early, mid, late, after, danger, near, landing, wall, lost,
                            (center - pos) @ DIR.T / 10, ROLL, np.arange(17) == 0,
                            np.full(17, p["invuln"]), np.full(17, len(shots) / 10)))
    geom[:, :9] = np.clip(geom[:, :9], -1, 4)
    if not np.isfinite(geom).all() or not np.isfinite(context).all():
        raise ValueError("invalid terrain geometry")
    return torch.from_numpy(context), torch.tensor(geom, dtype=torch.float32)


def gun_features(raw, terrain=None, *, slots=None):
    """17 x S x 15 gun features; path displacement from terrain walk instead of rectangle clip."""
    room, player = raw["room"], raw["player"]
    if raw.get("attack_version") != 1:
        raise ValueError("gun features require attack_version=1 (reset with attack_probe=1)")
    enemies = room["enemies"]
    s = len(enemies) if slots is None else int(slots)
    if s < len(enemies) or s < 1:
        raise ValueError("invalid gun slot count")
    pos = np.array([player["x"] - room["base_x"], player["y"] - room["base_y"]], dtype=float)
    if terrain is None:
        terrain = Terrain.from_raw(raw)
    rows = sorted(_gun(e, player) for e in enemies)
    features = np.zeros((17, s, GUN_N), np.float64)
    features[:, :len(rows), :7] = rows
    travel = (terrain.walk(pos)[:, SAMPLES] - pos) / SCALE
    delta = travel[:, None, :, :] - features[:, :, None, 3:5]
    c, sn = features[:, :, 5, None], features[:, :, 6, None]
    features[:, :, 7::2] = delta[..., 0] * c + delta[..., 1] * sn
    features[:, :, 8::2] = delta[..., 1] * c - delta[..., 0] * sn
    result = torch.tensor(features, dtype=torch.float32)
    if not torch.isfinite(result).all():
        raise ValueError("nonfinite gun features")
    return result


def _exits(raw, end_rel, end_local, pairs, terrain, t_end):
    """8-direction short-step availability from landing, using swept wall segments."""
    p = raw["player"]
    t = t_end
    L = SPEED * (t - 0.722)
    target_rel = end_rel[:, None, :] + DIR[1:9] * L
    free = np.asarray(terrain.exits(end_local, DIR[1:9], L), dtype=bool).copy()
    if pairs:
        _, rel, half, v = map(np.asarray, zip(*pairs))
        start = rel + v * 0.722 - end_rel[:, None, None, :]
        finish = rel + v * t - target_rel[:, :, None, :]
        gap, _ = segments(start, finish, half)
        free &= (gap >= 0).all(-1)
    shots = raw["projectiles"]["items"]
    if shots:
        b = np.array([[o["x"] - p["x"], o["y"] - p["y"], o["vx"], o["vy"], o["radius"]] for o in shots])
        start = b[:, :2] + 0.722 * b[:, 2:4] - end_rel[:, None, None, :]
        delta = b[:, :2] + t * b[:, 2:4] - target_rel[:, :, None, :] - start
        u = np.clip(-(start * delta).sum(-1) / np.maximum(1e-12, (delta * delta).sum(-1)), 0, 1)
        free &= (((start + u[..., None] * delta) ** 2).sum(-1) > (b[:, 4] + RADIUS) ** 2).all(-1)
    return free.mean(1)


def body_features(raw, previous=None, terrain=None, *, slots=None):
    """17 x S x 19 body features with terrain paths, wall crossing and exits."""
    if raw.get("body_version") != BODY_VERSION:
        raise ValueError("body features require body_version=1")
    enemies = raw["room"]["enemies"]
    s = len(enemies) if slots is None else int(slots)
    if s < len(enemies) or s < 1 or len({e["body_id"] for e in enemies}) != len(enemies):
        raise ValueError("invalid body slot count")
    if any(not obj.get("body") for obj in [raw["player"], *enemies]):
        raise ValueError("incomplete body observation")
    if terrain is None:
        terrain = Terrain.from_raw(raw)
    room, p = raw["room"], raw["player"]
    pos = np.array([p["x"] - room["base_x"], p["y"] - room["base_y"]], dtype=float)
    path_local = terrain.walk(pos)
    t = TIMES_ALL
    path = path_local - pos  # relative to start position
    end_idx = DURATION_INDEX
    end = path[:, end_idx]
    end_local = path_local[:, end_idx]
    pairs = _pairs(raw)
    exits = _exits(raw, end, end_local, pairs, terrain, t[-1])
    hist, dt = _history(raw, previous)
    states = observe_enemies_safe(raw)
    if pairs:
        owners, rel, half, velocity = map(np.asarray, zip(*pairs))
        delta = rel + t[None, :, None, None] * velocity - path[:, :, None, :]
        gap, hit = segments(delta[:, :-1], delta[:, 1:], half)
        first = np.where(gap < 0, t[:-1, None] + np.diff(t)[:, None] * hit, np.inf).min(1)
        travel = gap[:, t[1:] <= 0.722].min(1)
        landing = gap[:, t[:-1] >= TIMES_ALL[19]].min(1)
        indices = np.searchsorted(t, TIMES_ALL[[0, 4, 8, 20]])
        samples = (abs(delta[:, indices]) - half).max(-1)
    result = np.zeros((17, s, BODY_N), dtype=np.float32)
    for i, (enemy, state) in enumerate(zip(enemies, states, strict=True)):
        x = result[:, i]
        last = hist.get(enemy["body_id"])
        x[:, :6] = (state.dx / 6, state.dy / 6, state.center / 6, (state.approach or 0) / 7,
                    float(last is not None), 0 if last is None else (last - state.center) / (7 * dt))
        if enemy["body_pairs"]:
            mask = owners == i
            now, early, mid, finish = samples[:, :, mask].min(-1).T
            during, late = travel[:, mask].min(1), landing[:, mask].min(1)
            contact = first[:, mask].min(1)
            x[:, 6] = 1
            x[:, 7:17] = np.column_stack((now / 2, early / 2, mid / 2, finish / 2, (finish - finish[0]) / 4,
                                          during / 2, late / 2, during < 0, np.maximum(0, 1 - contact),
                                          (during - now) / 4))
        x[:, 17] = np.where(np.arange(17) >= 9, 0.722, DT)
        x[:, 18] = exits
    if not np.isfinite(result).all():
        raise ValueError("invalid body terrain features")
    order = sorted(range(s), key=lambda i: result[:, i].tobytes())
    return torch.from_numpy(result[:, order].clip(-2, 2))


def observe_enemies_safe(raw):
    from .enemy_state import observe_enemies
    return observe_enemies(raw)


def build(model, raw, previous=None):
    """Returns (x, ctx, geom, guns, bodies) for arbitrary enemy count n >= 1.

    x has shape (17, 30 + 34n), matching scripts/adr210_init.Net.pack column order.
    model is the frozen Explore/Net instance.
    """
    room = raw["room"]
    n = len(room["enemies"])
    if n < 1:
        raise ValueError("need at least one enemy")
    if raw.get("attack_version") != 1 or raw.get("body_version") != 1:
        raise ValueError("terrain observation requires attack_probe=1 and body_probe=1")
    terrain = Terrain.from_raw(raw)
    ctx, geom = project(raw, terrain)
    with torch.no_grad():
        z, _ = model.base.course.candidates(ctx[None])
    guns = gun_features(raw, terrain)
    bodies = body_features(raw, previous, terrain)
    x = torch.cat((geom, z[0], guns.flatten(1), bodies.flatten(1)), dim=-1)
    return x, ctx, geom, z[0], guns, bodies


@torch.no_grad()
def choose(model, raw, previous=None, button=False):
    """Deterministic argmax choice with the frozen model on survival-terrain-v1 features."""
    x = build(model, raw, previous)[0]
    logits, value = forward_packed(model, x, button=button)
    a = int(logits.argmax())
    return dict(x=x, a=a, v=float(value[0]), n=len(raw["room"]["enemies"]), logits=logits[0])


@torch.no_grad()
def forward_packed(model, x, *, button=False):
    """Model forward for packed x of shape (17, 30+34n) or (B, 17, 30+34n), any n >= 1."""
    if x.ndim == 2:
        x = x[None]
    w = x.shape[-1]
    n = (w - GEOM_WIDTH - Z_WIDTH) // (GUN_N + BODY_N)
    if n < 1 or w != 30 + 34 * n or x.shape[1] != 17:
        raise ValueError(f"unexpected packed shape {tuple(x.shape)}")
    geom = x[:, :, :GEOM_WIDTH]
    z = x[:, :, GEOM_WIDTH:GEOM_WIDTH + Z_WIDTH].contiguous()
    guns = x[:, :, GEOM_WIDTH + Z_WIDTH:GEOM_WIDTH + Z_WIDTH + GUN_N * n].reshape(-1, 17, n, GUN_N)
    bodies = x[:, :, GEOM_WIDTH + Z_WIDTH + GUN_N * n:].reshape(-1, 17, n, BODY_N)
    latent = model.base.course.actor[:-1](z)
    logits, value = model.base(torch.cat((geom, latent), dim=-1))
    logits, value = model.combine(logits, value, guns)
    h = torch.cat((bodies, model.body_encoder(bodies)), dim=-1).sum(2)
    logits = logits + model.body_actor(h).squeeze(-1)
    value = value + model.body_critic(h.mean(1)).squeeze(-1)
    if button:
        logits = logits.clone()
        logits[:, :, 9:] = -torch.inf
    if not torch.isfinite(logits).all():
        raise ValueError("nonfinite terrain logits")
    return logits, value
