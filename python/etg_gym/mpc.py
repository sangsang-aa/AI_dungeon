"""Six-step receding-horizon features for the fixed, empty Demo A room."""
import numpy as np
from torch import nn
from stable_baselines3.common.torch_layers import BaseFeaturesExtractor

DT = 1 / 15
SPEED = 7.
RADIUS = .35
angles = np.arange(8) * (np.pi / 4)
DIR = np.vstack(([0., 0.], np.column_stack((np.sin(angles), np.cos(angles))))).astype("f")
TIMES = np.arange(7, dtype="f") * DT
# Each first move lasts two ticks. The best continuation is reconsidered
# on the next observation. The diagonal corresponds to holding a direction.
OFFSETS = SPEED * (DIR[:, None, None, :] * np.minimum(TIMES, 2*DT)[None, None, :, None]
                   + DIR[None, :, None, :] * np.maximum(TIMES - 2*DT, 0)[None, None, :, None])
WIDTH = 16
# Pilot center extrema in this fixed room, also used by roll prediction.
PILOT_LOW = np.array([1.438, 2.125])
PILOT_HIGH = np.array([18.563, 19.375])
WALL_BAND = 2.2 - (1 + RADIUS)


def validate_walk_bounds(version):
    if type(version) is not int or version not in (0, 1):
        raise ValueError("walk_bounds must be 0 (legacy) or 1 (Pilot 20x20)")


def paths(raw, *, walk_bounds=0):
    validate_walk_bounds(walk_bounds)
    room, p = raw["room"], raw["player"]
    if not room.get("fixed") or (room["dims_x"], room["dims_y"]) != (20, 20):
        raise ValueError("Requires the empty 20x20 fixed arena")
    pos = np.array([p["x"] - room["base_x"], p["y"] - room["base_y"]], dtype="f")
    # Preserve the float32 prediction grid and clip each leg independently.
    if walk_bounds:
        lo, hi = PILOT_LOW.astype("f"), PILOT_HIGH.astype("f")
    else:
        lo, hi = 1 + RADIUS, 19 - RADIUS
    turn = np.clip(pos + OFFSETS[:, :, 2:3], lo, hi)
    curve = np.clip(pos + OFFSETS, lo, hi)
    curve[:, :, 3:] = np.clip(turn + OFFSETS[:, :, 3:] - OFFSETS[:, :, 2:3], lo, hi)
    if walk_bounds:
        curve[:, :, 0] = pos
    return pos, curve


def clearance(curve, entities, base, default_radius):
    """Closest swept separation for each leg, including contacts between ticks."""
    if not entities:
        return np.full(curve.shape[:-2] + (6,), 10., dtype="f")
    e = np.array([[o["x"]-base[0], o["y"]-base[1], o.get("vx", 0),
                   o.get("vy", 0), o.get("radius") or default_radius] for o in entities], dtype="f")
    rel = curve[:, :, None, :, :] - (e[:, None, :2] + TIMES[None, :, None] * e[:, None, 2:4])
    start, delta = rel[..., :-1, :], np.diff(rel, axis=-2)
    dot = np.einsum("...i,...i->...", start, delta)
    speed2 = np.einsum("...i,...i->...", delta, delta)
    u = np.clip(-dot / np.maximum(speed2, 1e-9), 0, 1)
    closest = start + u[..., None] * delta
    distance = np.sqrt(np.einsum("...i,...i->...", closest, closest))
    return (distance - (RADIUS + e[:, 4, None])).min(axis=2)


def threat_gaps(raw, curve):
    room = raw["room"]
    base = (room["base_x"], room["base_y"])
    return (clearance(curve, raw["projectiles"]["items"], base, .15),
            clearance(curve, room.get("enemies", []), base, .38))


def stop_guard(raw, *, walk_bounds=0):
    """Return eligible movement directions only if stopping risks imminent contact."""
    validate_walk_bounds(walk_bounds)
    if raw["player"]["invuln"]:
        return []
    _, curve = paths(raw, walk_bounds=walk_bounds)
    gap = np.minimum(*threat_gaps(raw, curve))
    if gap[0, 0, :3].min() > 0:
        return []
    best = gap[1:].min(axis=-1).max(axis=-1)
    return (np.flatnonzero(best > 0) + 1).tolist()


def features(raw, previous, age, predictive=True, *, walk_bounds=0):
    room, p = raw["room"], raw["player"]
    pos, curve = paths(raw, walk_bounds=walk_bounds)
    base = (room["base_x"], room["base_y"])
    bullets = raw["projectiles"]["items"]
    enemies = room.get("enemies", [])
    heading = DIR @ DIR[previous]
    same = np.arange(9) == previous
    if walk_bounds:
        # Same effective width and slope on all four reachable edges.
        future = curve[:, :, 1:]
        margin = np.minimum(future - PILOT_LOW, PILOT_HIGH - future).min(axis=(-2, -1))
        wall = np.clip(WALL_BAND - margin, 0, WALL_BAND).astype("f")
    else:
        edge = np.minimum(curve, 20 - curve).min(axis=-1)
        wall = np.clip((2.2-edge[:, :, 1:]) / 1.0, 0, 1).max(axis=-1)
    risk = np.zeros((9, 5), dtype="f")
    if predictive:
        b, e = threat_gaps(raw, curve)
        danger = np.maximum(np.clip(1 - b / .75, 0, 1),
                            np.clip(1 - e / 1.1, 0, 1))
        costs = (danger * np.linspace(1., .65, 6)).max(axis=-1) + .35 * wall
        risk[:] = np.column_stack((costs.min(axis=1), costs.diagonal(),
                                   danger[:, 0, :2].max(axis=-1),
                                   costs.mean(axis=1), (costs > .65).mean(axis=1)))
    def proximity(items):
        if not items:
            return np.zeros(9)
        xy = np.array([[o["x"]-base[0], o["y"]-base[1]] for o in items], dtype="f")
        d = np.linalg.norm(curve[:, 0, 2, None] - xy, axis=-1).min(axis=1)
        return np.clip(1 - d / 5, 0, 1)
    context = np.column_stack((same, heading, (np.arange(9)==0), DIR @ ((10-pos)/10),
                               wall.diagonal(), proximity(enemies), proximity(bullets),
                               np.full(9, min(1., age/.5)), np.full(9, p["hp"]/3),
                               np.full(9, float(p["invuln"])), np.full(9, previous==0)))
    return np.column_stack((risk, context)).astype("f")


class DirectionScores(BaseFeaturesExtractor):
    """Shared candidate scorer. The PPO action head can adapt all nine logits."""
    def __init__(self, observation_space, fixed_penalty=True):
        super().__init__(observation_space, features_dim=9)
        self.fixed_penalty = fixed_penalty
        # The finite-horizon arena appends a clock after the legacy columns.
        self.score = nn.Sequential(nn.Linear(observation_space.shape[-1], 48), nn.Tanh(), nn.Linear(48, 32),
                                   nn.Tanh(), nn.Linear(32, 1))

    def forward(self, x):
        scores = self.score(x).squeeze(-1)
        if self.fixed_penalty:
            scores = scores - 5 * x[..., 0] - 2 * x[..., 1]
        return scores
