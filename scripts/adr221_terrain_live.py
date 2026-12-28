"""ADR-221: read engine wall boxes and pit cells in the fixed room (terrain_probe=1).

--live connects to the running game, sends one reset that asks for terrain, and saves the
first observation that carries the fields. Without --live it re-checks a saved observation.
No policy, no weights, no actions beyond the reset.
"""
import argparse
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import numpy as np  # noqa: E402

from etg_gym.ipc import EtgClient  # noqa: E402
from etg_gym.mpc import PILOT_HIGH, PILOT_LOW  # noqa: E402

PLAYER_COLLIDER_LAYER = 1  # CollisionLayer.PlayerCollider: the box that collides with walls

TOLERANCE = 0.1


class TerrainClient(EtgClient):
    def terrain(self):
        if self.sock is None:
            raise ConnectionError("missing socket")
        self.seq += 1
        request = dict(seq=self.seq, reset=1, body_probe=1, terrain_probe=1, client_time=int(time.time() * 1000))
        self.sock.sendall((json.dumps(request, separators=(",", ":")) + "\n").encode())
        return request


def first_with_terrain(net, limit=60):
    for _ in range(limit):
        raw = net.recv_obs()
        if "wall_boxes" in raw.get("room", {}) and raw.get("player", {}).get("body"):
            return raw
    raise RuntimeError(f"no terrain field within {limit} observations")


def player_offsets(raw):
    """Player-collider extents relative to (player.x, player.y) in room-local cells."""
    room, p = raw.get("room", {}), raw.get("player", {})
    boxes = [b for b in (p.get("body") or [])
             if b.get("enabled") and not b.get("trigger") and b.get("layer") == PLAYER_COLLIDER_LAYER]
    if not boxes:
        raise ValueError("no enabled PlayerCollider box in observation")
    bx, by = room.get("base_x"), room.get("base_y")
    if bx is None or by is None or p.get("x") is None or p.get("y") is None:
        raise ValueError("missing player or room position")
    px, py = p["x"] - bx, p["y"] - by
    dx0 = min(b["min"][0] - bx - px for b in boxes)
    dy0 = min(b["min"][1] - by - py for b in boxes)
    dx1 = max(b["min"][0] + b["size"][0] - bx - px for b in boxes)
    dy1 = max(b["min"][1] + b["size"][1] - by - py for b in boxes)
    out = (float(dx0), float(dy0), float(dx1), float(dy1))
    if not all(np.isfinite(out)) or out[0] >= out[2] or out[1] >= out[3]:
        raise ValueError("degenerate player collider")
    return out


def reachable(room, offsets):
    """Player-centre limits implied by wall boxes crossed by the room-centre axes.

    `offsets` = (dx0, dy0, dx1, dy1) of the player collider relative to its position.
    A wall box [x0, x1] x [y0, y1] blocks player centres in [x0 - dx1, x1 - dx0] etc.
    """
    boxes, pits = room.get("wall_boxes"), room.get("pits")
    if boxes is None or pits is None:
        raise ValueError("terrain fields are null")
    b = np.asarray(boxes, dtype=float).reshape(-1, 4)
    if not len(b) or not np.isfinite(b).all() or (b[:, 2:] <= 0).any():
        raise ValueError("invalid wall boxes")
    dx0, dy0, dx1, dy1 = offsets
    x0, y0, x1, y1 = b[:, 0], b[:, 1], b[:, 0] + b[:, 2], b[:, 1] + b[:, 3]
    cx, cy = room["dims_x"] / 2.0, room["dims_y"] / 2.0
    left_mask = (x1 <= cx) & (y0 <= cy) & (cy <= y1)
    right_mask = (x0 >= cx) & (y0 <= cy) & (cy <= y1)
    bottom_mask = (y1 <= cy) & (x0 <= cx) & (cx <= x1)
    top_mask = (y0 >= cy) & (x0 <= cx) & (cx <= x1)
    if not (left_mask.any() and right_mask.any() and bottom_mask.any() and top_mask.any()):
        raise ValueError("room-centre axes do not cross all four walls")
    return dict(
        boxes=int(len(b)), pits=int(len(pits)), player_offsets=[round(v, 6) for v in offsets],
        left=float(x1[left_mask].max() - dx0),
        right=float(x0[right_mask].min() - dx1),
        bottom=float(y1[bottom_mask].max() - dy0),
        top=float(y0[top_mask].min() - dy1),
    )


def compare(limits):
    """Each side against the measured Pilot centre range of the fixed room."""
    expected = dict(left=PILOT_LOW[0], right=PILOT_HIGH[0], bottom=PILOT_LOW[1], top=PILOT_HIGH[1])
    rows = {k: dict(box=round(limits[k], 3), measured=round(float(expected[k]), 3),
                    diff=round(abs(limits[k] - float(expected[k])), 3)) for k in expected}
    return dict(sides=rows, passed=all(r["diff"] <= TOLERANCE for r in rows.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--from", dest="from_path", default=None, help="re-check a saved observation JSON")
    parser.add_argument("--out", default=str(ROOT / "artifacts" / "adr221_real_rooms" / "terrain01"))
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = Path(args.from_path) if args.from_path else out / "obs.json"
    if args.live and not args.from_path:
        net = TerrainClient()
        net.connect()
        try:
            net.terrain()
            raw = first_with_terrain(net)
        finally:
            net.close()
        path.write_text(json.dumps(raw), encoding="utf-8")
    raw = json.loads(path.read_text(encoding="utf-8"))
    room = raw["room"]
    report = dict(fixed=room.get("fixed"), dims=[room.get("dims_x"), room.get("dims_y")], seq=raw.get("seq"))
    try:
        limits = reachable(room, player_offsets(raw))
        report.update(limits=limits, comparison=compare(limits) if room.get("fixed") else None,
                      passed_in_fixed_room=compare(limits)["passed"] if room.get("fixed") else None)
    except ValueError as error:
        report.update(error=str(error), passed_in_fixed_room=False)
    (out / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
