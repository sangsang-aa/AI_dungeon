"""ADR-135: current-frame roll geometry for the empty 20x20 Pilot arena."""
import numpy as np

from .mpc import DIR, PILOT_LOW as LOW, PILOT_HIGH as HIGH

# Fixed calibration from 306 clean rolls in the previous batch. No live file I/O.
PROFILE = "pilot20-v1"
DURATION = .722
DISTANCES = np.array([0., .35177, .70402, 1.08458, 1.47335, 1.85886, 2.24378,
                      2.63130, 3.00704, 3.34174, 3.64842, 3.83239, 4.00587,
                      4.17327, 4.33854, 4.49843, 4.65079, 4.80991, 4.96975,
                      5.17603, 5.39169])
TIMES = np.linspace(0., DURATION, len(DISTANCES))
OFFSETS = DIR[1:, None] * DISTANCES[:, None]
# Distances in room units. Keep resolution around contact without a hard risk label.
SCALE = np.array([6., 10., 10.])


def geometry(raw):
    """Eight (net travel, landing separation, minimum separation) rows in tiles."""
    room, player = raw["room"], raw["player"]
    if not room["fixed"] or (room["dims_x"], room["dims_y"]) != (20, 20):
        raise ValueError("Roll calibration requires the fixed 20x20 room")
    origin = np.array([room["base_x"], room["base_y"]])
    pos = np.array([player["x"], player["y"]]) - origin
    enemies = np.asarray([[e["x"], e["y"], e["vx"], e["vy"]] for e in room["enemies"]], float)
    if not len(enemies) or not np.isfinite(enemies).all() or not np.isfinite(pos).all():
        raise ValueError("Invalid player or enemy state for roll prediction")
    # Clip each sampled axis separately, then sweep the relative segments.
    curves = (pos + OFFSETS).clip(LOW, HIGH)
    future = enemies[:, None, :2] - origin + TIMES[:, None] * enemies[:, None, 2:]
    rel = curves[:, None] - future
    start = rel[:, :, :-1]
    change = np.diff(rel, axis=2)
    speed2 = np.einsum("...i,...i->...", change, change)
    t = (-np.einsum("...i,...i->...", start, change) / np.maximum(speed2, 1e-12)).clip(0., 1.)
    closest = np.linalg.norm(start + t[..., None]*change, axis=-1).min(axis=(1, 2))
    landing = np.linalg.norm(rel[:, :, -1], axis=-1).min(axis=1)
    travel = np.linalg.norm(curves[:, -1] - pos, axis=1)
    return np.column_stack((travel, landing, closest))


def roll_features(raw):
    """The stop row has no roll. Keep the old observation and clock intact."""
    result = np.zeros((9, 3), dtype=np.float32)
    result[1:] = geometry(raw) / SCALE
    if not np.isfinite(result).all() or np.any(result < 0) or np.any(result > 4):
        raise ValueError("Out-of-range roll geometry")
    return result
