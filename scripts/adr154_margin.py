"""Compare stationary risk diagnostics and wall penalty eligibility, outside training."""
import argparse
from collections import Counter
from pathlib import Path

import numpy as np

from etg_gym.mpc import PILOT_LOW, PILOT_HIGH, WALL_BAND, features
from etg_gym.roll_metrics import hazard, is_pinned
from scripts.adr154_walk import ROOTS, inputs, rp


def edges():
    result = {}
    for key, x, y in (("left", PILOT_LOW[0], 10.), ("right", PILOT_HIGH[0], 10.),
                      ("bottom", 10., PILOT_LOW[1]), ("top", 10., PILOT_HIGH[1])):
        raw = dict(room=dict(fixed=True, dims_x=20, dims_y=20, base_x=0., base_y=0., enemies=[]),
                   player=dict(x=x, y=y, invuln=False, hp=3.), projectiles=dict(items=[]))
        result[key] = dict(legacy=float(features(raw, 0, 0)[0, 9]),
                           clip_only=float(np.clip(2.2-min(x, 20-x, y, 20-y), 0., 1.)),
                           pilot=float(features(raw, 0, 0, walk_bounds=1)[0, 9]))
        assert abs(result[key]["pilot"]-.85) < 1e-6
    return result


def compare(rows):
    c = Counter()
    for previous, row in zip(rows, rows[1:]):
        raw = previous["raw"]
        if not raw["player"]["rolling"]:
            c["free"] += 1
            old, new = (hazard(raw, walk_bounds=v) for v in (0, 1))
            for i, k in enumerate(("horizon", "near")):
                c[k+"_old"] += int(old[i])
                c[k+"_new"] += int(new[i])
                c[k+"_added"] += int(new[i] and not old[i])
                c[k+"_removed"] += int(old[i] and not new[i])
                c[k+"_stop_changed"] += int(old[i] != new[i] and row["action"][0] == 0)
        info = row["info"]
        if info["episode_reason"] == "death" or not 0 <= info["displacement"] < .05:
            continue
        c["low_displacement"] += 1
        raw = row["raw"]
        p, room = raw["player"], raw["room"]
        pos = np.array([p["x"]-room["base_x"], p["y"]-room["base_y"]])
        # Equality to the band limit has zero observation cost.
        close = np.minimum(pos-PILOT_LOW, PILOT_HIGH-pos).min() < WALL_BAND-1e-6
        original = is_pinned(raw, info["displacement"])
        c["old_pinned"] += int(original)
        c["margin_pinned"] += int(close)
        c["only_old"] += int(original and not close)
        c["only_margin"] += int(close and not original)
        c["paid"] += int(info.get("wall_pin_penalty", 0.) > 0.)
        c["paid_outside_margin"] += int(not close and info.get("wall_pin_penalty", 0.) > 0.)
    return c


def run():
    result = dict(edges=edges(), groups={}, sources={}, scripts={})
    for p in (Path(__file__), rp.ROOT/"scripts/adr154_walk.py", rp.ROOT/"python/etg_gym/mpc.py",
              rp.ROOT/"python/etg_gym/roll_metrics.py"):
        result["scripts"][p.name] = rp.sha256(p)
    for group in ("147", "149"):
        total = Counter()
        for _, _, src, _, _ in inputs(group):
            rows = rp.read_rows(src)
            rp._require_complete_episode(rows)
            result["sources"][str(src.relative_to(rp.ROOT))] = rp.sha256(src)
            total.update(compare(rows))
        result["groups"][group] = dict(total)
        print(group, dict(total), flush=True)
    return result


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists() or any(args.output.resolve().is_relative_to(p.resolve()) for p in ROOTS.values()):
        parser.error("Choose a new output outside the input folders")
    rp.save_new_json(args.output, run())
