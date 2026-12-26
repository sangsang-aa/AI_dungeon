"""Check two-step straight walking forecasts on already executed actions."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from etg_gym.mpc import DIR, DT, SPEED
from etg_gym.roll_prediction import LOW, HIGH
from scripts.adr151_physics import describe, rp, xy


def compare(pos, direction, actual):
    target = pos + DIR[direction] * SPEED * (2*DT)
    old = np.clip(target, 1.35, 18.65)
    trial = np.clip(target, LOW, HIGH)
    boundary = not np.allclose(old, trial, atol=.001, rtol=0)
    return boundary, float(np.linalg.norm(actual-old)), float(np.linalg.norm(actual-trial))


def run(root):
    counts, stats, hashes = Counter(), defaultdict(list), {}
    for arm, games in rp.load_json(root/"progress.json").items():
        for name, rec in games.items():
            path = root/arm/name/str(len(rec["rejected"]))/(name+".jsonl")
            hashes[str(path.relative_to(root))] = rp.sha256(path)
            rows = rp.read_rows(path)
            room = rows[0]["raw"]["room"]
            base = [room["base_x"], room["base_y"]]
            for i, row in enumerate(rows[:-1]):
                p = row["raw"]["player"]
                group = "locked" if p["rolling"] else "free"
                counts[group] += 1
                pos = xy(p)-base
                if np.linalg.norm(pos-np.clip(pos, 1.35, 18.65)) > .001:
                    counts[group+"_shift"] += 1
                if p["rolling"] or i+2 >= len(rows):
                    continue
                a, b = rows[i+1:i+3]
                if a["action"] != b["action"] or a["action"][1] or b["info"]["death_delta"]:
                    continue
                move = a["action"][0]
                if not move:
                    continue
                diff, old, trial = compare(pos, move, xy(b["raw"]["player"])-base)
                key = "different" if diff else "same"
                stats[key+"_nominal"].append(old)
                stats[key+"_trial"].append(trial)
                if diff:
                    counts["improved"] += int(trial < old)
                    counts["worse"] += int(trial > old)
    assert counts["locked"]+counts["free"] == 37774
    return dict(script=rp.sha256(Path(__file__)), sources=hashes,
                counts=dict(counts), error={k: describe(v) for k, v in stats.items()})


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists() or args.output.resolve().is_relative_to(args.root.resolve()):
        parser.error("Choose a new file outside the recordings")
    result = run(args.root.resolve())
    rp.save_new_json(args.output, result)
    print(result["counts"], result["error"])
