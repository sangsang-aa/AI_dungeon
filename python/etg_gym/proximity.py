"""Decision-time proximity, in arena tiles. No action or damage inputs."""
from math import hypot, isfinite
from typing import NamedTuple


class Proximity(NamedTuple):
    distance: float
    high: bool
    intensity: float


def proximity(raw, threshold=2.0):
    """Half intensity at threshold. This score is not a hit probability."""
    if not isfinite(threshold) or threshold <= 0:
        raise ValueError("invalid threshold")
    p = raw["player"]
    if not all(isfinite(p[k]) for k in ("x", "y")):
        raise ValueError("invalid player")
    nearest = float("inf")
    for e in raw["room"]["enemies"]:
        d = hypot(e["x"] - p["x"], e["y"] - p["y"])
        if not isfinite(d):
            raise ValueError("invalid enemy")
        nearest = min(nearest, d)
    ratio = nearest / threshold
    return Proximity(nearest, nearest <= threshold, 1.0 / (1.0 + ratio * ratio))
