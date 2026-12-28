"""Current, closest and final enemy proximity for all 17 fixed-room candidates."""
from dataclasses import dataclass
import numpy as np

from .body_collision import _paths
from .roll_prediction import DURATION, TIMES


@dataclass(frozen=True)
class ActionProximity:
    # Axis order: action, enemy in snapshot order, (now, closest, end).
    distances: np.ndarray
    nearest: np.ndarray
    risk: np.ndarray
    vs_stop: np.ndarray


def predict_proximity(raw, threshold=2., *, horizon=DURATION):
    """Positive vs_stop means closer than holding still. No damage or action labels."""
    room, p = raw["room"], raw["player"]
    enemies = room["enemies"]
    if room.get("all", len(enemies)) != len(enemies):
        raise ValueError("incomplete enemy list")
    if not np.isfinite(threshold) or threshold <= 0:
        raise ValueError("invalid threshold")
    times, path = _paths(raw)
    if horizon <= 0 or horizon not in TIMES:
        raise ValueError("expected a calibrated trajectory time")
    n = np.searchsorted(times, horizon, side="right")
    states = np.array([[e[k] for k in ("x", "y", "vx", "vy")] for e in enemies],
                      dtype=float).reshape(-1, 4)
    if not np.isfinite(states).all():
        raise ValueError("invalid enemy state")
    future = states[:, None, :2] - [p["x"], p["y"]] + states[:, None, 2:] * times[:n, None]
    rel = future[None] - path[:, None, :n]
    start, change = rel[:, :, :-1], np.diff(rel, axis=2)
    dot = np.einsum("...i,...i->...", start, change)
    norm2 = np.einsum("...i,...i->...", change, change)
    frac = np.divide(-dot, norm2, out=np.zeros_like(dot), where=norm2>0).clip(0, 1)
    closest = np.linalg.norm(start + frac[..., None]*change, axis=-1).min(axis=-1)
    now, end = (np.linalg.norm(rel[:, :, i], axis=-1) for i in (0, -1))
    distances = np.stack((now, closest, end), axis=-1)
    nearest = distances.min(axis=1, initial=np.inf)
    risk = 1 / (1 + (nearest / threshold)**2)
    return ActionProximity(distances, nearest, risk, risk - risk[0])
