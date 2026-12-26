"""Replay per-projectile evidence without rewriting the live labels."""
import argparse
import math
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from etg_gym.env import BULLET_KIN_GUID, RED_SHOTGUN_GUID
from etg_gym.roll_credit_audit import audit_windows
from scripts.adr151_physics import describe
from scripts.adr152_probe import episode, PLAN, rp


def vector(shot, field):
    v = np.asarray(shot[field], dtype=float)
    if v.shape != (2,) or not np.isfinite(v).all():
        raise ValueError(field)
    return v


def candidate(s):
    """For the measured straight shots at unit time scales only."""
    nominal = vector(s, "nominal")
    if s["local"] != 1:
        raise ValueError("Local time scale")
    if not s["scripted"]:
        return nominal
    script = s["script"]
    if (not script or script["manual"] or script["disabled"] or script["scale"] != 1
            or script["speed"] is None or not math.isfinite(script["speed"]) or script["speed"] < 0):
        raise ValueError("Unsupported scripted motion")
    v = vector(script, "v")
    if not np.any(v) and script["speed"] > 0:
        if not np.any(nominal):
            raise ValueError("No direction")
        return nominal * (script["speed"]/np.linalg.norm(nominal))
    return v


def entry_time(player, box, velocity):
    """First straight-line contact in game seconds if the player stays put."""
    delta = np.array(box[0])-player[0]
    half = (np.array(box[1])+player[1])/2
    if delta @ velocity >= 0:
        return None
    enter, leave = 0., math.inf
    for d, h, v in zip(delta, half, velocity):
        if v == 0:
            if abs(d) > h:
                return None
        else:
            t1, t2 = (-h-d)/v, (h-d)/v
            enter, leave = max(enter, min(t1, t2)), min(leave, max(t1, t2))
    return float(enter) if enter <= leave else None


def incoming(player, box, velocity):
    t = entry_time(player, box, velocity)
    return t is not None and t <= .4


def threats(launch, factory):
    assert launch["mult"] == 1 and launch["player"] is not None
    ids = [s["id"] for s in launch["shots"]]
    assert all(i > 0 for i in ids) and len(ids) == len(set(ids))
    return {s["id"] for s in launch["shots"]
            if incoming(launch["player"], s["box"], factory(s))}


def tracks(rows):
    grouped = defaultdict(list)
    counts = defaultdict(Counter)
    errors = defaultdict(lambda: defaultdict(list))
    box_errors = defaultdict(lambda: defaultdict(list))
    sources = defaultdict(lambda: defaultdict(list))
    for i, row in enumerate(rows):
        raw = row["raw"]
        frame = raw["shot_probe"]["current"]
        assert frame["frame"] == raw["frame"] and abs(frame["time"]-raw["time"]) < .001
        assert frame["mult"] == 1 and frame["player"]
        assert len(frame["shots"]) == len(raw["projectiles"]["items"])
        for s, original in zip(frame["shots"], raw["projectiles"]["items"]):
            for field, keys in (("nominal", ("vx", "vy")), ("pos", ("x", "y"))):
                assert max(abs(vector(s, field)-[original[k] for k in keys])) < .0006
            track = grouped[s["id"]]
            assert s["id"] > 0 and s["box"]
            if track:
                assert track[-1][0]+1 == i and track[-1][2]["owner"] == s["owner"]
            track.append((i, frame["time"], s))
    for track in grouped.values():
        label = {BULLET_KIN_GUID: "kin", RED_SHOTGUN_GUID: "red"}[track[0][2]["owner"]]
        c = counts[label]
        c["tracks"] += 1
        for j, (_, t, s) in enumerate(track):
            c["frames"] += 1
            stage = "first" if j == 0 else "later"
            speeds = dict(nominal=vector(s, "nominal"), body=vector(s, "body"), candidate=candidate(s))
            if s["scripted"]:
                c["scripted"] += 1
                speeds["script"] = vector(s["script"], "v")
                sources[label]["script_speed"].append(s["script"]["speed"])
            center = vector(s["box"], 0)
            sources[label]["offset"].append(float(np.linalg.norm(center-vector(s, "pos"))))
            for k, v in speeds.items():
                sources[label][k].append(float(np.linalg.norm(v)))
                if not v.any():
                    c[stage+"_"+k+"_zero"] += 1
            for steps in (1, 6):
                if j+steps >= len(track):
                    continue
                _, t1, end = track[j+steps]
                dt = t1-t
                assert dt > 0
                delta = vector(end, "pos")-vector(s, "pos")
                box_delta = vector(end["box"], 0)-center
                key = f"{label}_{stage}_{steps}"
                for k, v in speeds.items():
                    errors[key][k].append(float(np.linalg.norm(delta-v*dt)))
                    box_errors[key][k].append(float(np.linalg.norm(box_delta-v*dt)))

    def summarize(groups):
        return {k: {n: describe(v) for n, v in g.items()} for k, g in groups.items()}

    return dict(counts=dict(counts), errors=summarize(errors), box_errors=summarize(box_errors),
                sources=summarize(sources))


def window_clean(rows, i, stop):
    if not rows[i]["raw"]["events"]["roll"]["vulnerable"]:
        return False
    land = next((j for j in range(i, stop) if not rows[j]["raw"]["player"]["rolling"]), None)
    if land is None:
        return False
    due = rows[land]["raw"]["time"]+.2
    for r in rows[i:]:
        if r["terminated"] or r["info"]["damage_taken"] or r["raw"]["events"]["roll"]["contact"]:
            return False
        if r["raw"]["time"] >= due-1e-9:
            return True
    return False


def rolls(rows):
    paid = {w["step"] for w in audit_windows(rows) if w["clean"]}
    starts = []
    for i, row in enumerate(rows):
        probe = row["raw"]["shot_probe"]
        assert bool(row["info"].get("roll_started")) == (probe["launch"] is not None)
        if probe["launch"] is not None:
            starts.append(i)
    events, stats = [], Counter()
    for i, stop in zip(starts, starts[1:]+[len(rows)]):
        raw = rows[i]["raw"]
        launch = raw["shot_probe"]["launch"]
        assert rows[i-1]["raw"]["frame"] <= launch["frame"] <= raw["frame"]
        old = set(launch["incoming"])
        assert old == threats(launch, lambda s: vector(s, "nominal"))
        trial = threats(launch, candidate)
        crossed = set()
        for r in rows[i:stop]:
            event = r["raw"]["events"]["roll"]
            now = set(r["raw"]["shot_probe"]["crossed"])
            assert crossed <= now and bool(now) == event["crossed"]
            assert len(old) == event["threats"] and bool(now & old) == event["matched"]
            crossed = now
        clean = window_clean(rows, i, stop)
        assert (i in paid) == (clean and bool(crossed & old))
        changed_hits = []
        for shot in launch["shots"]:
            if shot["id"] in (old ^ trial) & crossed:
                boxes = launch["player"], shot["box"]
                changed_hits.append(dict(id=shot["id"], owner=shot["owner"],
                                         old_s=entry_time(*boxes, vector(shot, "nominal")),
                                         trial_s=entry_time(*boxes, candidate(shot))))
        events.append(dict(step=i, old=sorted(old), trial=sorted(trial), cross=sorted(crossed),
                           changed_hits=changed_hits,
                           clean=clean, contact=event["contact"], effective=i in paid,
                           trial_effective=clean and bool(trial & crossed)))
        stats["starts"] += 1
        stats["contact"] += int(event["contact"])
        stats["crossed"] += int(bool(crossed))
        stats["changed_set"] += int(old != trial)
        for key, group in (("old", old), ("trial", trial)):
            stats[key+"_threat"] += int(bool(group))
            stats[key+"_idle"] += int(event["vulnerable"] and not group)
            stats[key+"_matched"] += int(bool(group & crossed))
            stats[key+"_effective"] += int(clean and bool(group & crossed))
    return dict(stats=dict(stats), events=events)


def run(root):
    results = {}
    for name, (_, enabled, _) in PLAN.items():
        paths = list((root/name).glob("*/summary.json"))
        assert len(paths) == 1
        rows, summary = episode(paths[0].parent, name, False)
        result = dict(summary=summary)
        if enabled:
            result.update(tracks(rows), **rolls(rows))
            assert result["stats"]["old_effective"] == summary["effective"]
            print(name, result["counts"], result["stats"])
        results[name] = result
    return dict(setup=rp.load_json(root/"setup.json"), audit=rp.sha256(Path(__file__)), runs=results)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists() or args.output.resolve().is_relative_to(args.root.resolve()):
        parser.error("Choose a new file outside the recordings")
    rp.save_new_json(args.output, run(args.root))
