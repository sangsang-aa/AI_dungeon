"""Current-frame features for the empty Pilot projectile course (offline v2)."""
from dataclasses import dataclass
from math import dist, hypot, isfinite

import numpy as np

from .ipc import check_shot_velocity

VERSION = "course-v2"
CAPACITY = 32


@dataclass(frozen=True)
class Snapshot:
    pos: tuple[float, float]
    hp: float
    rolling: bool
    invulnerable: bool
    # Relative box centres, measured velocity and half-width, ordered by geometry.
    shots: tuple[tuple[float, ...], ...]


def snapshot(raw):
    """Validate the two sensors. Discard identities before packing features."""
    check_shot_velocity(raw, 1)
    room, player = raw["room"], raw["player"]
    probe, group = raw["shot_probe"]["current"], raw["projectiles"]
    if not (room["fixed"] and room["dims_x"] == room["dims_y"] == 20
            and room["all"] == room["escape_count"] == group["enemy"] == 0
            and room["enemies"] == [] and probe["frame"] == raw["frame"]
            and abs(probe["time"] - raw["time"]) <= .002 and probe["mult"] == 1):
        raise ValueError("wrong room or stale sensor")
    (px, py), size = probe["player"]
    pos = (px-room["base_x"], py-room["base_y"])
    if not (size == [.5, .625] and all(0 <= z <= 20 for z in pos)
            and dist((px, py), (player["x"], player["y"])) <= .1
            and player["max_hp"] == 3 and player["armor"] == 0 and 0 <= player["hp"] <= 3
            and type(player["rolling"]) is type(player["invuln"]) is bool):
        raise ValueError("invalid Pilot state")
    items, measured = group["items"], probe["shots"]
    if not (group["count"] == len(items) == len(measured) <= CAPACITY):
        raise ValueError("missing shots or capacity exceeded")
    by_id = {item["course_id"]: item for item in items}
    if len(by_id) != len(items):
        raise ValueError("duplicate projectile")
    shots = []
    for q in measured:
        item = by_id.pop(q["course_id"], None)
        if item is None:
            raise ValueError("unpaired projectile")
        (x, y), dims = q["box"]
        vx, vy = q["body"]
        if not (dims == [.375, .375] and abs(item["radius"]-.1875) < .002
                and abs(x-item["x"]) <= .07 and abs(y-item["y"]) <= .07
                and q["local"] == 1 and not q["scripted"] and q["owner"] == ""):
            raise ValueError("unverified projectile geometry")
        if not (0 < hypot(vx, vy) <= 20
                and dist((vx, vy), (item["vx"], item["vy"])) < .01
                and dist((vx, vy), q["nominal"]) < .01):
            raise ValueError("invalid body velocity")
        shots.append((x-px, y-py, vx, vy, dims[0]/2))
    return Snapshot(pos, player["hp"], player["rolling"], player["invuln"], tuple(sorted(shots)))


def check_action(move, button, lock, previous_button):
    """Same directed move and roll constraints as FixedRoomRollEnv.step."""
    if (type(move) is not int or move not in range(9)
            or type(button) is not int or button not in (0, 1)
            or button and (not move or previous_button)
            or lock and (move != lock or button)):
        raise ValueError("illegal directed roll action")


def pack(state, goal, lock, button):
    """Only visible state, acknowledged controls and current task progress."""
    if (len(goal) != 7 or not all(isfinite(z) and -1 <= z <= 1 for z in goal)
            or bool(lock) != state.rolling or lock not in range(9) or button not in (0, 1)
            or len(state.shots) > CAPACITY):
        raise ValueError("invalid course observation")
    shots = np.zeros((CAPACITY, 6), dtype=np.float32)
    for i, (dx, dy, vx, vy, radius) in enumerate(state.shots):
        shots[i] = (1, dx/20, dy/20, vx/20, vy/20, radius)
    player = (*[v/20 for v in state.pos], state.hp/3, state.rolling, state.invulnerable, button)
    return dict(goal=np.asarray(goal, dtype=np.float32),
                player=np.asarray(player, dtype=np.float32),
                lock=np.eye(9, dtype=np.float32)[lock], shots=shots)
