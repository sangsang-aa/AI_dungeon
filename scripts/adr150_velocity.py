"""Supplement to ADR-150. Diagnose reported velocity against logged displacement."""
import argparse
from collections import Counter, deque
from pathlib import Path

import numpy as np

from scripts.adr150_roll_risk import hit_evidence, late_risks, rp, xy, vel, bullet_roll_features
from etg_gym.roll_credit_audit import audit_windows


def index(raw):
    groups = {}
    for b in raw["projectiles"]["items"]:
        groups.setdefault((b["vx"], b["vy"]), []).append(b)
    return {k: v[0] for k, v in groups.items() if len(v) == 1 and k != (0., 0.)}


def segments(frames):
    history = deque(maxlen=7)
    for raw in frames:
        history.append((raw["time"], index(raw)))
        if len(history) < 7:
            continue
        t0, first = history[0]
        dt = raw["time"] - t0
        assert dt > 0
        for k in first:
            if all(k in g for _, g in history):
                yield xy(history[-1][1][k]) - xy(first[k]), np.array(k) * dt


def scale_raw(raw, scale):
    items = [dict(b, vx=b["vx"]*scale, vy=b["vy"]*scale) for b in raw["projectiles"]["items"]]
    return dict(raw, projectiles=dict(raw["projectiles"], items=items))


def speed_stats(steps, scale=None):
    actual, expected = (np.array(v) for v in zip(*steps))
    length2 = (expected**2).sum(1)
    ratio = np.sum(actual * expected, axis=1) / length2

    def pct(x):
        return np.percentile(x, [10, 50, 90]).tolist()

    if scale is None:
        scale = float(np.median(ratio))
    return dict(n=len(ratio), ratio=pct(ratio),
                original=pct(np.linalg.norm(actual-expected, axis=1)),
                scaled=pct(np.linalg.norm(actual-scale*expected, axis=1)))


def onset(frames, start, prev, bullet):
    key = (bullet["vx"], bullet["vy"])
    first = prev
    for i in range(prev, start-1, -1):
        bs = [b for b in frames[i]["projectiles"]["items"] if (b["vx"], b["vy"]) == key]
        if len(bs) > 1:
            return "ambiguous"
        if not bs:
            break
        first = i
    return first-start


def diagnose(frames, roll, scale):
    start, d, hit = roll["step"]-1, roll["direction"], roll["hit"]
    raw = scale_raw(frames[start], scale)
    post = bool(bullet_roll_features(raw)[d, 1])
    mid, end = late_risks(raw)[d-1].tolist()
    result = dict(arm=roll["arm"], name=roll["name"], step=roll["step"],
                  outcome=roll["outcome"], group=roll["group"], post=post, mid=mid, end=end,
                  near=roll["flags"]["near"], old=roll["flags"]["post"])
    if roll["outcome"] == "hit":
        e = hit_evidence(raw, scale_raw(frames[hit-1], scale), frames[hit])
        for c in e["candidates"]:
            b = frames[hit-1]["projectiles"]["items"][c["index"]]
            c["first_offset"] = onset(frames, start, hit-1, b)
        result["evidence"] = e
    return result


def summarize(batch):
    hits = [r for r in batch if r["outcome"] == "hit"]
    controls = [r for r in batch if r["outcome"] == "clean"]
    effective = [r for r in batch if r["effective"]]
    assert all(r["outcome"] == "clean" for r in effective)
    out = dict(hits=len(hits), controls=len(controls),
               effective=len(effective),
               association=dict(Counter(h["evidence"]["tag"] for h in hits)))
    for name, keys in (("raw", ["old"]), ("scaled", ["post"]), ("mid", ["mid"]),
                       ("end", ["end"]), ("late", ["mid", "end"]), ("current", ["old", "near"]),
                       ("scaled_existing", ["post", "near"]), ("proposal", ["mid", "end", "near"])):
        out[name] = [sum(any(r[k] for k in keys) for r in group) for group in (hits, controls, effective)]
    return out


def run(root, report):
    original = rp.load_json(report)
    games = rp.load_json(root/"progress.json")
    stats, records = {}, []
    scale = None
    for arm in ("due", "launch"):
        for name in [f"train{i:02}" for i in range(1, 7)] + ["det1", "sample1"]:
            path = root / arm / name / str(len(games[arm][name]["rejected"])) / (name+".jsonl")
            assert rp.sha256(path) == original["source"][str(path.relative_to(root))]
            rows = rp.read_rows(path)
            paid = {w["step"] for w in audit_windows(rows) if w["clean"]}
            assert len(paid) == games[arm][name]["effective"]
            frames = [r["raw"] for r in rows]
            del rows
            stat = speed_stats(segments(frames), scale)
            stats[arm+"_"+name] = stat
            if scale is None:
                scale = stat["ratio"][1]
            if stat["scaled"][1] >= stat["original"][1]:
                raise ValueError(f"Median error failed to improve in {arm} {name}: {stat}")
            batch = [dict(diagnose(frames, r, scale), effective=r["step"] in paid)
                     for r in original["rolls"] if (r["arm"], r["name"]) == (arm, name)]
            assert sum(w["effective"] for w in batch) == len(paid)
            records.extend(batch)
    assert len(records) == len(original["rolls"])
    groups = dict(calibration=[r for r in records if (r["arm"], r["name"]) == ("due", "train01")],
                  remaining=[r for r in records if r["name"].startswith("train") and
                             (r["arm"], r["name"]) != ("due", "train01")],
                  training=[r for r in records if r["name"].startswith("train")])
    for arm in games:
        for name in ("det1", "sample1"):
            groups[arm+"_"+name] = [r for r in records if (r["arm"], r["name"]) == (arm, name)]
    return dict(scale=scale, speeds=stats, summary={k: summarize(v) for k, v in groups.items()},
                rolls=records, script=rp.sha256(Path(__file__)), source=rp.sha256(report))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(args.root.resolve()) or args.output.exists():
        parser.error("Choose a new output file outside the source run")
    result = run(args.root, args.report)
    rp.save_new_json(args.output, result)
    print(result["scale"], result["summary"])
