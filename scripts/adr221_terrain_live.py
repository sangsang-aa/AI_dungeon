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
from etg_gym.mpc import PILOT_HIGH, PILOT_LOW, RADIUS  # noqa: E402

TOLERANCE = 0.1


class TerrainClient(EtgClient):
    def terrain(self):
        if self.sock is None:
            raise ConnectionError("missing socket")
        self.seq += 1
        request = dict(seq=self.seq, reset=1, terrain_probe=1, client_time=int(time.time() * 1000))
        self.sock.sendall((json.dumps(request, separators=(",", ":")) + "\n").encode())
        return request


def first_with_terrain(net, limit=60):
    for _ in range(limit):
        raw = net.recv_obs()
        if "wall_boxes" in raw.get("room", {}):
            return raw
    raise RuntimeError(f"no terrain field within {limit} observations")


def reachable(room):
    """Player-centre limits implied by the boxes of the empty fixed room, plus the box count."""
    boxes = room.get("wall_boxes")
    pits = room.get("pits")
    if boxes is None or pits is None:
        raise ValueError("terrain fields are null")
    b = np.asarray(boxes, dtype=float).reshape(-1, 4)
    if not len(b) or not np.isfinite(b).all() or (b[:, 2:] <= 0).any():
        raise ValueError("invalid wall boxes")
    low, high = b[:, :2], b[:, :2] + b[:, 2:]
    return dict(
        boxes=int(len(b)), pits=int(len(pits)),
        left=float(high[high[:, 0] < 5, 0].max() + RADIUS),
        right=float(low[low[:, 0] > 15, 0].min() - RADIUS),
        bottom=float(high[high[:, 1] < 5, 1].max() + RADIUS),
        top=float(low[low[:, 1] > 15, 1].min() - RADIUS),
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
    parser.add_argument("--out", default=str(ROOT / "artifacts" / "adr221_real_rooms" / "terrain01"))
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "obs.json"
    if args.live:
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
        limits = reachable(room)
        report.update(limits=limits, comparison=compare(limits) if room.get("fixed") else None,
                      passed_in_fixed_room=compare(limits)["passed"] if room.get("fixed") else None)
    except ValueError as error:
        report.update(error=str(error), passed_in_fixed_room=False)
    (out / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
