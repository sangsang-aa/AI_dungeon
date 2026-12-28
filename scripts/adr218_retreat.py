"""Optional one-decision retreat for the fixed arena. Main only replays saved frames."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import hypot, isfinite
from pathlib import Path

import numpy as np

from etg_gym.action_proximity import predict_proximity
from etg_gym.body_collision import _paths
from etg_gym.mpc import PILOT_LOW, PILOT_HIGH
from etg_gym.roll_prediction import TIMES

ROOT = Path("artifacts/adr215_distance/run01")
OUT = Path("artifacts/adr218_retreat")
SHORT = TIMES[4]
EPS = 1e-6


def retreat(frame, action, *, free, legal=range(1, 9)):
    """Return the original action or one walk. Caller supplies current decision eligibility."""
    if not free or action != 0:
        return action
    p, room = frame["player"], frame["room"]
    if (p["rolling"] or p["invuln"] or frame["projectiles"]["count"]
            or not room["fixed"] or (room["dims_x"], room["dims_y"]) != (20, 20)):
        return action
    enemies = room["enemies"]
    if not enemies or len(enemies) != room.get("all", len(enemies)):
        return action
    if not all(isfinite(e[k]) for e in enemies for k in ("x", "y", "vx", "vy")):
        return action
    if min(hypot(e["x"]-p["x"], e["y"]-p["y"]) for e in enemies) > 2:
        return action
    routes = predict_proximity(frame, horizon=SHORT).nearest
    times, offsets = _paths(frame)
    pos = np.array([p["x"]-room["base_x"], p["y"]-room["base_y"]])
    end = pos + offsets[:, np.searchsorted(times, SHORT)]
    wall = np.minimum(end - PILOT_LOW, PILOT_HIGH - end).min(axis=1)
    start, _, hold = routes[0]
    allowed = set(legal)
    options = [a for a in range(1, 9) if a in allowed and
               routes[a, 1] >= start - EPS and routes[a, 2] > max(start, hold) + EPS
               and wall[a] >= min(.5, wall[0]) - EPS]
    return max(options, key=lambda a: (routes[a, 2], wall[a]), default=action)


def read(path):
    return json.loads(path.read_bytes())


def audit():
    sources = defaultdict(dict)
    train = read(Path("artifacts/adr217_stop_credit/report.json"))["train"]
    for arm, group in train.items():
        for r in group["near"]:
            sources[arm, "train", r["episode"]][r["seq"]] = "train_near"
    for r in read(Path("artifacts/adr216_stop_context/verified.json"))["phases"]["eval"]["samples"]:
        if r["group"].startswith("near_") or r["group"] == "far_quiet":
            label = "eval_near" if r["group"].startswith("near_") else "eval_quiet"
            sources[r["arm"], "eval", int(r["episode"])][r["seq"]] = label
    output = []
    for (arm, phase, number), selected in sorted(sources.items()):
        home = ROOT / arm / phase / f"{number:02}"
        meta = read(home / "accepted.json")
        folder = home / str(meta["attempt"])

        def checked(name, key):
            blob = (folder / name).read_bytes()
            if sha256(blob).hexdigest() != meta["row"][key]:
                raise ValueError(f"evidence drift {home}")
            return blob

        decisions = {seq-1: a for seq, a, _, d in json.loads(checked("live.json", "record"))["trace"]
                     if d is not None}
        seen = set()
        for line in checked("wire.jsonl", "wire").splitlines():
            item = json.loads(line)
            if item["kind"] != "recv":
                continue
            f = item["raw"]
            seq = f["seq"]
            if seq not in selected:
                continue
            if decisions[seq] != 0 or seq in seen:
                raise ValueError(f"invalid stop {seq}")
            seen.add(seq)
            a = retreat(f, decisions[seq], free=True)
            label = selected[seq]
            if label == "eval_quiet" and a:
                raise ValueError(f"changed quiet stop {seq}")
            routes = predict_proximity(f, horizon=SHORT).nearest
            gain = float(routes[a, 2]-routes[0, 2])
            if a and (gain <= 0 or routes[a, 1] < routes[0, 0]-EPS or a not in range(1, 9)):
                raise ValueError(f"invalid direction {seq}")
            output.append(dict(group=label, arm=arm, episode=number, seq=seq,
                               action=a, distance=float(routes[0, 0]), gain=gain))
        if seen != selected.keys():
            raise ValueError(f"missing frames {home}")
    counts = Counter(r["group"] for r in output)
    if counts != dict(train_near=187, eval_near=6, eval_quiet=111):
        raise ValueError(counts)
    changed = Counter(r["group"] for r in output if r["action"])
    return dict(counts=dict(counts), changed=dict(changed), seconds=float(SHORT), frames=output)


if __name__ == "__main__":
    report = audit()
    OUT.mkdir(exist_ok=True)
    target = OUT / "report.json"
    if target.exists():
        if read(target) != report:
            raise ValueError("changed report")
    else:
        target.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf8")
    print(json.dumps({k: report[k] for k in ("counts", "changed", "seconds")}))
