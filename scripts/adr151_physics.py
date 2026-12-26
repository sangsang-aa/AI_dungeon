"""Read-only ADR-151 audit of trajectory geometry and reported velocity."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

import numpy as np

from etg_gym.roll_prediction import LOW, HIGH
from scripts.adr150_velocity import segments, rp, xy, vel


HISTORY = {
    "135": "adr135_short/20261224_pair8/obs68",
    "136": "adr136_red_shotgun/short_20261224/red",
    "137": "adr137_long_pressure/short_20261224/red2",
    "139": "adr139_two_red/train_20261224/redonly",
    "144": "adr144_bullet_native_aux/train_20261225_122029/redonly",
}


def describe(values):
    if not len(values):
        return {"n": 0}
    p = np.percentile(values, [0, 10, 50, 90, 100])
    return dict(n=len(values), **dict(zip(("min", "p10", "p50", "p90", "max"), p.tolist())))


def speed_bucket(v):
    return "5" if abs(v-5) < .25 else "8" if abs(v-8) < .25 else "other"


def source_paths(root):
    for tag, folder in HISTORY.items():
        for i in range(1, 4):
            name = f"train{i:02}"
            yield tag, rp.ROOT/"artifacts"/folder/name/"0"/(name+".jsonl")
    for arm, games in rp.load_json(root/"progress.json").items():
        for name, rec in games.items():
            yield "149", root/arm/name/str(len(rec["rejected"]))/(name+".jsonl")


def physics(frames, values, counts):
    # DeathGuard may already have spawned a fresh room in the terminal receipt.
    changes = [i for i in range(1, len(frames))
               if frames[i]["events"]["death_count"] != frames[i-1]["events"]["death_count"]]
    if changes:
        assert changes == [len(frames)-1]
        counts["death_resets"] += 1
        frames = frames[:-1]
    room = frames[0]["room"]
    base = np.array([room["base_x"], room["base_y"]])
    roster = [e["guid"] for e in room["enemies"]]
    counts["episodes"] += 1
    counts["frames"] += len(frames)
    enemy = np.array([[xy(e) for e in r["room"]["enemies"]] for r in frames])
    ev = np.array([[vel(e) for e in r["room"]["enemies"]] for r in frames])
    times = np.array([r["time"] for r in frames])
    assert np.all(np.diff(times) > 0) and np.max(np.diff(times)) <= .200001
    values["dt"].extend(np.diff(times))
    for lag in (1, 6, 11):
        dt = times[lag:]-times[:-lag]
        delta = enemy[lag:] - enemy[:-lag]
        values[f"enemy_error_{lag}"].extend(np.linalg.norm(delta-ev[:-lag]*dt[:, None, None], axis=2).ravel())
        values[f"enemy_static_error_{lag}"].extend(np.linalg.norm(delta, axis=2).ravel())
    positions = np.array([xy(r["player"])-base for r in frames])
    values["x"].extend(positions[:, 0])
    values["y"].extend(positions[:, 1])
    shifted = np.linalg.norm(positions - np.clip(positions, 1.35, 18.65), axis=1)
    counts["mpc_start_shifted"] += int((shifted > .001).sum())
    values["mpc_start_shift"].extend(shifted)
    counts["player_jumps_over_2"] += int((np.linalg.norm(np.diff(positions, axis=0), axis=1) > 2.).sum())
    for i, r in enumerate(frames):
        assert [e["guid"] for e in r["room"]["enemies"]] == roster
        assert len(r["projectiles"]["items"]) == r["projectiles"]["enemy"]
        for b in r["projectiles"]["items"]:
            counts["reported_"+speed_bucket(np.hypot(b["vx"], b["vy"]))] += 1
        if i and not r["player"]["rolling"] and not frames[i-1]["player"]["rolling"]:
            p = r["player"]
            dt = r["time"] - frames[i-1]["time"]
            if abs(p["speed"]-7) < .01 and np.all(positions[i] > LOW+.5) and np.all(positions[i] < HIGH-.5):
                values["walking_speed"].append(float(np.linalg.norm(positions[i]-positions[i-1])/dt))
                values["walk_end_velocity_error"].append(float(np.linalg.norm(
                    positions[i]-positions[i-1]-dt*vel(p))))
    for actual, expected in segments(frames):
        ratio = float((actual @ expected) / (expected @ expected))
        values["ratio"].append(ratio)
        counts["apparent_at_nominal_8_"+speed_bucket(8*ratio)] += 1
    # Verify the assumed observation array ordering rather than treating it as a persistent ID.
    counts["enemy_jumps_over_1"] += int((np.linalg.norm(np.diff(enemy, axis=0), axis=2) > 1.).sum())
    return roster


def run(root):
    values, counts, sources, rosters = {}, {}, {}, {}
    for tag, path in source_paths(root):
        sources[str(path.relative_to(rp.ROOT))] = rp.sha256(path)
        with path.open(encoding="utf-8") as stream:
            frames = [json.loads(line)["raw"] for line in stream]
        roster = physics(frames, values.setdefault(tag, defaultdict(list)), counts.setdefault(tag, Counter()))
        assert rosters.setdefault(tag, roster) == roster
    result = {}
    for tag, data in values.items():
        assert counts[tag]["reported_8"] > 0
        assert not counts[tag]["reported_5"] and not counts[tag]["reported_other"]
        result[tag] = dict(roster=rosters[tag], counts=dict(counts[tag]),
                           distributions={k: describe(v) for k, v in data.items()})
    return dict(source=sources, script=rp.sha256(Path(__file__)), stats=result)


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
    for k, s in result["stats"].items():
        print(k, s["counts"], s["distributions"]["ratio"])
