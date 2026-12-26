"""ADR-141: stateless geometric roll guide for the fixed 20x20 pilot room.

Only suggests a roll on vulnerable, ready, unlocked frames with a stationary
projectile threat (`threat_bullets`). Pure functions of `(raw, lock, ...)`; the
only randomness is torch's global RNG so seeded replay is bit-identical.
"""
import numpy as np
import torch

from .mpc import DIR, RADIUS
from .roll_prediction import DISTANCES, DURATION, HIGH, LOW, TIMES

# Offline-calibrated constants frozen by ADR-141 (not tuned on test episodes).
THREAT_HALF = 0.26
THREAT_HORIZON = 0.4
T_INV = 0.25
OVERLAP_R = 0.30
POST_MAX_T = 0.62
MIN_LAND_ENEMY_D = 1.0
MAX_WALL_CLIP_LOSS = 0.8
DT_SAMPLE = 0.03

# Include both 0 and the exact POST_MAX_T endpoint for the landing check.
TS = np.append(np.arange(0.0, POST_MAX_T - 1e-9, DT_SAMPLE), POST_MAX_T)
ROLL_DISTANCES = np.interp(TS, TIMES, DISTANCES)
T_INV_MASK = TS <= T_INV + 1e-9
POST_MASK = TS > T_INV + 1e-9

# ADR-156: the split is a diagnostic boundary, not a guaranteed invulnerability time.
LATE_START = .40
SWEEP_TIMES = np.unique(np.r_[T_INV, LATE_START, POST_MAX_T, TIMES[TIMES > T_INV]])
SWEEP_OFFSETS = DIR[1:, None] * np.interp(SWEEP_TIMES, TIMES, DISTANCES)[:, None]
SWEEP_WIDTHS = np.diff(SWEEP_TIMES)
EARLY_SEGMENTS = SWEEP_TIMES[1:] <= LATE_START

# ADR-146 cross-potential reward constants (frozen by offline calibration; not tuned online).
CP_RISK_HORIZON = 0.922  # roll DURATION (0.722) + landing check (0.2)
CP_T_GRID = np.linspace(0.0, CP_RISK_HORIZON, 37)
CP_W_TIME = np.linspace(1.0, 0.65, len(CP_T_GRID))
CP_POST_INV = CP_T_GRID > T_INV + 1e-9
CP_SUB_T = np.linspace(0.0, T_INV, 21)


def threat_bullets(raw):
    """Indices into raw['projectiles']['items'] matching RollEvidence.Incoming.

    Uses box-slab intersection over [0, THREAT_HORIZON] from rest with half
    extent THREAT_HALF + bullet radius (offline match 94.4%, MAE 0.081).
    """
    player = raw["player"]
    px, py = player["x"], player["y"]
    out = []
    for i, b in enumerate(raw["projectiles"]["items"]):
        x, y = b["x"] - px, b["y"] - py
        vx, vy = b["vx"], b["vy"]
        if x * vx + y * vy >= 0.0:
            continue
        half = THREAT_HALF + b["radius"]
        enter, exit_ = 0.0, THREAT_HORIZON
        ok = True
        for pos, vel in ((x, vx), (y, vy)):
            if vel == 0.0:
                if abs(pos) > half:
                    ok = False
                    break
            else:
                a, c = (-half - pos) / vel, (half - pos) / vel
                enter = max(enter, min(a, c))
                exit_ = min(exit_, max(a, c))
        if ok and enter <= exit_:
            out.append(i)
    return out


def score_rolls(raw):
    """8 direction scores (keys 1..8) for straight linear bullet extrapolation.

    Each value holds matched, avoid, post_hit, wall_loss, score plus the boolean
    good_match / good_avoid labels. m=0 (no roll) is omitted.
    """
    room, player = raw["room"], raw["player"]
    if not room["fixed"] or (room["dims_x"], room["dims_y"]) != (20, 20):
        raise ValueError("Roll guide calibration requires the fixed 20x20 room")
    origin = np.array([room["base_x"], room["base_y"]], dtype=float)
    pos = np.array([player["x"], player["y"]], dtype=float) - origin
    items = raw["projectiles"]["items"]
    tb = threat_bullets(raw)
    if items:
        bpos = np.array([[b["x"], b["y"]] for b in items], dtype=float) - origin
        bvel = np.array([[b["vx"], b["vy"]] for b in items], dtype=float)
        bthr = np.array([OVERLAP_R + b["radius"] for b in items], dtype=float)
        future = bpos[None] + TS[:, None, None] * bvel[None]  # (T, B, 2)
    enemies = raw["room"].get("enemies") or []
    if enemies:
        epos = np.array([[e["x"], e["y"]] for e in enemies], dtype=float) - origin

    result = {}
    for m in range(1, 9):
        path = np.clip(pos[None] + DIR[m] * ROLL_DISTANCES[:, None], LOW, HIGH)
        wall_loss = float(ROLL_DISTANCES[-1] - np.linalg.norm(path[-1] - pos))
        if items:
            overlap = np.linalg.norm(future - path[:, None, :], axis=-1) <= bthr[None]
            matched = bool(tb) and bool(overlap[T_INV_MASK][:, tb].any())
            avoid = not bool(overlap.any())
            post_overlap = bool(overlap[POST_MASK].any())
        else:
            matched, avoid, post_overlap = False, True, False
        land_enemy_near = bool(len(enemies) and (np.linalg.norm(epos - path[-1][None], axis=1) < MIN_LAND_ENEMY_D).any())
        post_hit = bool(post_overlap or land_enemy_near)
        wall_ok = wall_loss <= MAX_WALL_CLIP_LOSS
        good_match = bool(matched and not post_hit and wall_ok)
        good_avoid = bool(avoid and not post_hit and wall_ok)
        score = 2.0 * good_match + 0.5 * good_avoid - wall_loss
        result[m] = dict(matched=bool(matched), avoid=bool(avoid), post_hit=post_hit,
                         wall_loss=wall_loss, score=float(score),
                         good_match=good_match, good_avoid=good_avoid)
    return result


def _uniform_choice(candidates):
    weights = torch.ones(len(candidates), dtype=torch.float32)
    idx = int(torch.multinomial(weights, 1).item())
    return candidates[idx]


def choose_guided(raw, lock, guide_mode="match", fallback_avoid_prob=0.0):
    """Return (move, roll, tag) or None. Never injects a roll without a threat.

    Tags: "match" for good_match uniform pick, "avoid" for fallback good_avoid
    pick (only when fallback_avoid_prob > 0). RNG draws happen only after the
    threat gate passes and candidate sets are non-empty, keeping call sequences
    identical between live capture and seeded replay.
    """
    if guide_mode != "match":
        raise ValueError(f"Unsupported guide_mode: {guide_mode}")
    if type(lock) is not int or not 0 <= lock <= 8:
        raise ValueError(f"Invalid controller lock: {lock}")
    if not 0.0 <= float(fallback_avoid_prob) <= 1.0:
        raise ValueError(f"Invalid fallback_avoid_prob: {fallback_avoid_prob}")
    player = raw["player"]
    if (lock != 0 or player["dodge_cd"] > 0 or player["rolling"] or player["invuln"]
            or not threat_bullets(raw)):
        return None
    scores = score_rolls(raw)
    good_match = [m for m, s in scores.items() if s["good_match"]]
    if good_match:
        return _uniform_choice(good_match), 1, "match"
    if fallback_avoid_prob > 0.0:
        good_avoid = [m for m, s in scores.items() if s["good_avoid"]]
        if good_avoid and float(torch.rand(1).item()) < fallback_avoid_prob:
            return _uniform_choice(good_avoid), 1, "avoid"
    return None

def bullet_roll_features(raw):
    """Three causal bullet-geometry features per roll direction (ADR-144 B).

    Returns (9, 3) float32 array (row 0 = zeros) in [0, 1]:
      col 0: fraction of T_INV sample times overlapping any threat bullet;
      col 1: fraction of POST_MASK sample times overlapping any bullet;
      col 2: wall-clip loss fraction of nominal roll travel.
    Pure function of current `raw` (linear bullet extrapolation, no future info).
    """
    room, player = raw["room"], raw["player"]
    if not room["fixed"] or (room["dims_x"], room["dims_y"]) != (20, 20):
        raise ValueError("Roll geometry requires the fixed 20x20 room")
    origin = np.array([room["base_x"], room["base_y"]], dtype=float)
    pos = np.array([player["x"], player["y"]], dtype=float) - origin
    items = raw["projectiles"]["items"]
    tb = threat_bullets(raw)
    paths = np.clip(pos[None, None, :] + DIR[1:, None, :] * ROLL_DISTANCES[None, :, None],
                    LOW, HIGH)
    wall_loss = ROLL_DISTANCES[-1] - np.linalg.norm(paths[:, -1, :] - pos[None], axis=-1)
    wall_frac = np.clip(wall_loss / ROLL_DISTANCES[-1], 0.0, 1.0)
    n_dir = 8
    if items:
        bpos = np.array([[b["x"], b["y"]] for b in items], dtype=float) - origin
        bvel = np.array([[b["vx"], b["vy"]] for b in items], dtype=float)
        bthr = np.array([OVERLAP_R + b["radius"] for b in items], dtype=float)
        future = bpos[None] + TS[:, None, None] * bvel[None]  # (T, B, 2)
        overlap = np.linalg.norm(
            paths[:, :, None, :] - future[None, :, :, :], axis=-1
        ) <= bthr[None, None, :]  # (8, T, B)
        assert overlap.shape == (n_dir, len(TS), len(items))
        post_frac = np.take(overlap, np.flatnonzero(POST_MASK), axis=1).any(axis=2).mean(axis=1)
        if tb:
            inv_sub = np.take(np.take(overlap, np.flatnonzero(T_INV_MASK), axis=1),
                              list(tb), axis=2)  # (8, n_inv, n_tb)
            inv_frac = inv_sub.any(axis=2).mean(axis=1)
        else:
            inv_frac = np.zeros(n_dir, dtype=float)
    else:
        inv_frac = np.zeros(n_dir, dtype=float)
        post_frac = np.zeros(n_dir, dtype=float)
    out = np.column_stack((inv_frac, post_frac, wall_frac)).astype(np.float32)
    result = np.zeros((9, 3), dtype=np.float32)
    assert out.shape == (8, 3), out.shape
    result[1:] = np.clip(out, 0.0, 1.0)
    if not np.isfinite(result).all():
        raise ValueError("Nonfinite bullet roll features")
    return result



def _swept_fractions(relative, radii):
    """Count each intersected time segment once, regardless of bullet multiplicity."""
    start = relative[:, :, :-1]
    change = np.diff(relative, axis=2)
    norm2 = np.einsum("...i,...i->...", change, change)
    u = -np.einsum("...i,...i->...", start, change) / np.maximum(norm2, 1e-12)
    closest = start + u.clip(0., 1.)[..., None] * change
    touched = (np.linalg.norm(closest, axis=-1) <= radii[None, :, None]).any(axis=1)
    spans = touched * SWEEP_WIDTHS
    early = spans[:, EARLY_SEGMENTS].sum(axis=1) / (LATE_START - T_INV)
    late = spans[:, ~EARLY_SEGMENTS].sum(axis=1) / (DURATION - LATE_START)
    return early.clip(0., 1.), late.clip(0., 1.)


def full_roll_features(raw):
    """ADR-156 columns 68–70 and separate transition diagnostics for directions 1–8."""
    room, player = raw["room"], raw["player"]
    if not room["fixed"] or (room["dims_x"], room["dims_y"]) != (20, 20):
        raise ValueError("Roll geometry requires the fixed 20x20 room")
    base = np.array([room["base_x"], room["base_y"]], dtype=float)
    pos = np.array([player["x"], player["y"]], dtype=float) - base
    path = np.clip(pos + SWEEP_OFFSETS, LOW, HIGH)
    out = np.zeros((9, 3), dtype=np.float32)
    out[1:, 2] = np.clip(1. - np.linalg.norm(path[:, -1]-pos, axis=1)/DISTANCES[-1], 0., 1.)
    early = np.zeros(8)
    items = raw["projectiles"]["items"]
    if items:
        p = np.array([[b["x"], b["y"]] for b in items], dtype=float) - base
        v = np.array([[b["vx"], b["vy"]] for b in items], dtype=float)
        radii = np.array([OVERLAP_R + b["radius"] for b in items])
        if not (np.isfinite(p).all() and np.isfinite(v).all() and np.isfinite(radii).all()):
            raise ValueError("Nonfinite projectile in roll window")
        # Preserve the legacy threat filter and sample grid for column 68.
        tb = threat_bullets(raw)
        if tb:
            inv = np.clip(pos + DIR[1:, None]*ROLL_DISTANCES[T_INV_MASK, None], LOW, HIGH)
            future = p[tb] + TS[T_INV_MASK, None, None]*v[tb]
            matched = np.linalg.norm(inv[:, :, None]-future, axis=-1) <= radii[tb]
            out[1:, 0] = matched.any(axis=2).mean(axis=1)
        future = p[:, None] + SWEEP_TIMES[:, None]*v[:, None]
        early, out[1:, 1] = _swept_fractions(path[:, None]-future, radii)
    if not np.isfinite(out).all():
        raise ValueError("Nonfinite full roll features")
    return out, early.astype(np.float32)


def cross_potential_factor(raw, m) -> float:
    """Return `C * safe` in [0, 1] for rolling in direction `m` (1..8) (ADR-146).

    Pure causal function of current `raw` (same post-step frame used by dodge.step):
      C: on CP_SUB_T (21 points over [0, T_INV]), segment-to-segment swept minimum
         distance between the clipped roll path and linearly extrapolated
         `threat_bullets(raw)`; with `excess = min_b(md_b - OVERLAP_R - radius_b)`,
         `C = clip(1 - excess / 0.35, 0, 1)` (0 when no threat bullets).
      safe = `clip(1 - risk_roll_92(m) / 0.5, 0, 1)`, where `risk_roll_92` uses mpc
         clearance radius RADIUS, bullet/enemy danger scales 0.75/1.1, i-frame bullet
         immunity for `t <= T_INV` (enemy contact danger kept), and linear weights
         `CP_W_TIME` (`linspace(1, .65, 37)`).
    """
    if type(m) is not int or not 1 <= m <= 8:
        raise ValueError(f"Invalid roll direction m: {m!r}")
    room, player = raw["room"], raw["player"]
    if not room.get("fixed") or (room["dims_x"], room["dims_y"]) != (20, 20):
        raise ValueError("Cross potential requires the fixed 20x20 room")
    origin = np.array([room["base_x"], room["base_y"]], dtype=float)
    pos = np.array([player["x"], player["y"]], dtype=float) - origin
    items = raw["projectiles"]["items"]
    tb = threat_bullets(raw)
    c_cross = 0.0
    if tb:
        tb_items = [items[i] for i in tb]
        bpos = np.array([[b["x"], b["y"]] for b in tb_items], dtype=float) - origin
        bvel = np.array([[b["vx"], b["vy"]] for b in tb_items], dtype=float)
        bthr = np.array([OVERLAP_R + b["radius"] for b in tb_items], dtype=float)
        psub = np.clip(pos[None] + DIR[m][None] * np.interp(CP_SUB_T, TIMES, DISTANCES)[:, None],
                       LOW, HIGH)  # (21, 2)
        bsub = bpos[None] + CP_SUB_T[:, None, None] * bvel[None]  # (21, n_tb, 2)
        rel = psub[None] - bsub.transpose(1, 0, 2)  # (n_tb, 21, 2)
        s, dl = rel[:, :-1], np.diff(rel, axis=1)
        u = np.clip(-(s * dl).sum(-1) / np.maximum((dl * dl).sum(-1), 1e-12), 0.0, 1.0)
        closest = s + u[..., None] * dl
        md = np.sqrt((closest * closest).sum(-1)).min(axis=-1)  # (n_tb,)
        excess = float((md - bthr).min())
        c_cross = float(np.clip(1.0 - excess / 0.35, 0.0, 1.0))

    dists = np.interp(CP_T_GRID, TIMES, DISTANCES)
    ppath = np.clip(pos[None] + DIR[m][None] * dists[:, None], LOW, HIGH)  # (37, 2)
    t_len = len(CP_T_GRID)
    if items:
        bpos = np.array([[b["x"], b["y"]] for b in items], dtype=float) - origin
        bvel = np.array([[b["vx"], b["vy"]] for b in items], dtype=float)
        bthr = np.array([RADIUS + b["radius"] for b in items], dtype=float)
        bfut = bpos[None] + CP_T_GRID[:, None, None] * bvel[None]
        gap = np.linalg.norm(ppath[:, None, :] - bfut, axis=-1) - bthr[None, :]  # (T, B)
        db = np.clip(1.0 - gap / 0.75, 0.0, 1.0)
        db[~CP_POST_INV, :] = 0.0
        dr = db.max(axis=1)  # (T,)
    else:
        dr = np.zeros(t_len, dtype=float)
    enemies = room.get("enemies") or []
    if enemies:
        epos = np.array([[e["x"], e["y"]] for e in enemies], dtype=float) - origin
        evel = np.array([[e.get("vx", 0.0), e.get("vy", 0.0)] for e in enemies], dtype=float)
        ethr = np.array([RADIUS + (e.get("radius") or 0.38) for e in enemies], dtype=float)
        efut = epos[None] + CP_T_GRID[:, None, None] * evel[None]
        egap = np.linalg.norm(ppath[:, None, :] - efut, axis=-1) - ethr[None, :]  # (T, E)
        de = np.clip(1.0 - egap / 1.1, 0.0, 1.0).max(axis=1)
        dr = np.maximum(dr, de)
    risk_roll_92 = float((dr * CP_W_TIME).max())
    safe = max(0.0, 1.0 - risk_roll_92 / 0.5)
    val = float(c_cross * safe)
    if not np.isfinite(val):
        raise ValueError("Nonfinite cross potential factor")
    return float(min(1.0, max(0.0, val)))
