"""Read-only ADR-173 replay. Predictions see only the pre-command scene."""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

import numpy as np

from etg_gym.mpc import DIR, SPEED, RADIUS, DT, features
from etg_gym.roll_guide import full_roll_features
from etg_gym.roll_prediction import LOW, HIGH, TIMES, DISTANCES, roll_features
from etg_gym.temporal import LAGS

ROOT = Path("artifacts/adr173_direction/check_20261226/run")
RED = "128db2f0781141bcb505d8f00f9e4d47"
T = np.unique(np.r_[TIMES, 2*DT, .25, .40])
ROLL = DIR[1:, None, :] * np.interp(T, TIMES, DISTANCES)[:, None]
FIRST = DIR[:, None, :] * (SPEED * np.minimum(T, 2*DT))[:, None]
NEXT = DIR[:, None, :] * (SPEED * np.maximum(T-2*DT, 0))[:, None]
LABELS = "ABCDE"


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def read(path):
    return json.loads(path.read_bytes())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def trajectories(pos):
    # Hold the first direction for two ticks, then independently clip leg two.
    lead = np.clip(pos+FIRST, LOW, HIGH)
    lead[:, 0] = pos
    walk = np.clip(lead[:, None]+NEXT[None], LOW, HIGH).reshape(81, len(T), 2)
    roll = np.clip(pos+ROLL, LOW, HIGH)
    paths = np.concatenate((walk, roll))
    paths[:, 0] = pos
    return paths


def gaps(paths, items):
    if not len(items):
        return np.full((len(paths), len(T)-1), 100.)
    obj = np.asarray(items, float)
    future = obj[:, None, :2] + T[:, None]*obj[:, None, 2:4]
    rel = paths[:, None]-future
    a, d = rel[:, :, :-1], np.diff(rel, axis=2)
    dot = lambda x, y: np.einsum("...i,...i->...", x, y)
    u = (-dot(a, d)/np.maximum(dot(d, d), 1e-12)).clip(0, 1)
    near = a + u[..., None]*d
    return (np.sqrt(dot(near, near))-RADIUS-obj[:, 4, None]).min(axis=1)


def classify(walk, roll, early):
    if walk[0]:
        return "A"
    if walk.any():
        return "B"
    if roll.any():
        return "C"
    return "D" if early.any() else "E"


def predict(raw):
    room, pl = raw["room"], raw["player"]
    x, y = room["base_x"], room["base_y"]
    pos = [pl["x"]-x, pl["y"]-y]

    def objects(items):
        return [[o["x"]-x, o["y"]-y, o["vx"], o["vy"], o["radius"]] for o in items]

    enemies = objects(room["enemies"])
    bullets = objects(raw["projectiles"]["items"])
    paths = trajectories(pos)
    b = gaps(paths, bullets)
    e = gaps(paths, enemies).min(axis=1)
    check(np.isfinite(b).all() and np.isfinite(e).all(), "Invalid geometry")
    walk_gap = np.minimum(b[:81].min(axis=1), e[:81]).reshape(9, 9)
    early = b[81:, T[1:] <= .25].min(axis=1) <= 0
    post = b[81:, T[:-1] >= .25].min(axis=1)
    late = b[81:, T[:-1] >= .40].min(axis=1)
    safe = np.minimum(post, e[81:]) > 0
    alt = np.minimum(late, e[81:]) > 0
    # For display choose the continuation with maximum minimum clearance.
    best = walk_gap.argmax(axis=1)
    best[0] = 0
    idx = np.r_[np.arange(9)*9 + best, 81:89]
    return dict(group=classify(walk_gap.ravel() > 0, safe, early),
                alt=classify(walk_gap.ravel() > 0, alt, early),
                escape=int((walk_gap[0, 1:] > 0).sum()),
                walk=int((walk_gap[1:] > 0).sum()), rolls=int(safe.sum()),
                trap=int((early & ~safe).sum()), early=early.tolist(),
                collision=(e[81:] <= 0).tolist(), unsafe=(~safe).tolist(),
                paths=paths[idx].round(3).tolist(), follow=best.tolist(),
                clearance=np.r_[walk_gap[np.arange(9), best], np.minimum(post, e[81:])].round(4).tolist(),
                enemies=enemies, bullets=bullets)


def eligible(prev, row):
    p = prev["raw"]["player"]
    return not (row["lock"] or p["rolling"] or p["invuln"] or p["dodge_cd"] > 0
                or (prev["action"] and prev["action"][1]))


def damage_window(times, total, i):
    edge = times[i-1]+1
    if times[-1]+1e-8 < edge:
        return None
    end = np.searchsorted(times, edge+1e-8, side="right")-1
    return round(float(total[end]-total[i-1]), 4)


def rebuild(rows):
    history, age, last = [], 0., 0
    errors = np.zeros(71)
    for i, row in enumerate(rows):
        info, raw = row["info"], row["raw"]
        reset = rows[0]["info"]["reset_ack_seq"]
        check(info["reset_ack_seq"] == reset
              and row["seq"] == i+reset == info["last_action_seq"] == raw["last_action_seq"]
              and info["seq"] == rows[0]["info"]["seq"]+i, "ACK mismatch")
        check([o["guid"] for o in raw["room"]["enemies"]] == [RED, RED], "Wrong enemies")
        if i:
            move = info["effective_move"]
            check(row["action"] == [move, info["requested_roll"]], "Action mismatch")
            age = (age if move == last else 0.)+info["dt"]
            last = move
        current = features(raw, last, age, walk_bounds=1)
        history.append(current)
        geom, _ = full_roll_features(raw)
        obs = np.column_stack([current, *(current-history[max(i-k, 0)] for k in LAGS),
                               np.full(9, info["remaining_s"]/30, np.float32),
                               roll_features(raw), geom])
        saved = np.asarray(row["obs"])
        check(saved.shape == (9, 71), "Wrong shape")
        errors = np.maximum(errors, abs(obs-saved).max(axis=0))
    check(np.isfinite(errors).all() and errors.max() <= 1e-5, f"obs error {errors.max()}")
    return errors


def episode(key, run):
    folder = ROOT/key/str(run["attempt"])
    meta = read(folder/"accepted.json")
    path = folder/"episode.jsonl"
    digest = sha(path)
    check(digest == meta["files"][path.name], "Trajectory hash mismatch")
    rows = [json.loads(line) for line in path.read_bytes().splitlines()]
    stats = run["stats"]
    times = np.array([r["info"]["game_time"] for r in rows])
    total = np.cumsum([r["info"]["damage_taken"] for r in rows])
    rolls = {r["step"]: r for r in meta["stats"]["rolls"]}
    check(len(rows) == stats["steps"]+1 and np.all(np.diff(times)>0)
          and abs(total[-1]-stats["damage"]) < 1e-6 and rows[0]["action"] is None
          and rows[-1]["terminated"] and not rows[-1]["truncated"]
          and rows[-1]["info"]["episode_reason"] == stats["end"] == "timeout", "Episode mismatch")
    check(set(rolls) == {i for i,r in enumerate(rows) if r["info"].get("roll_started")}
          and len(rolls) == stats["starts"] and sum(r["crossed"] for r in rolls.values()) == stats["crossed"]
          and sum(r["contact"] for r in rolls.values()) == stats["contacts"], "Roll mismatch")
    errors = rebuild(rows)
    frames = []
    for i in range(1, len(rows)):
        prev, r = rows[i-1:i+1]
        if not eligible(prev, r):
            continue
        pred = predict(prev["raw"])
        move, button = r["action"]
        receipt = rolls.get(i)
        if receipt:
            check(move == receipt["direction"] and button, "Launch mismatch")
        pred.update(ep=key, step=i, mode=meta["mode"], t=round(times[i-1]-times[0], 4),
                    hint=any(row[68] > 0 for row in prev["obs"]),
                    act=move+8 if receipt else move, request=button,
                    action="roll" if receipt else ("walk" if move else "stop"),
                    damage=damage_window(times, total, i),
                    crossed=receipt["crossed"] if receipt else None,
                    contact=receipt["contact"] if receipt else None)
        frames.append(pred)
    return frames, dict(sha256=digest, seed=meta["seed"], steps=len(rows)-1,
                        starts=len(rolls), damage=total[-1], eligible=len(frames),
                        errors=errors.tolist())


def segments(frames, field="group"):
    runs = []
    for f in frames:
        if (not runs or runs[-1][-1]["ep"] != f["ep"] or runs[-1][-1]["step"]+1 != f["step"]
                or (field and runs[-1][-1][field] != f[field])):
            runs.append([])
        runs[-1].append(f)
    return runs


def outcomes(frames):
    valid = [f for f in frames if f["damage"] is not None]
    return dict(n=len(frames), complete=len(valid), hurt=sum(f["damage"]>0 for f in valid),
                actions=dict(Counter(f["action"] for f in frames)))


def confusion(frames, feature, target):
    counts = Counter()
    for f in frames:
        flag = f[feature][f["act"]-9]
        counts["tp" if flag and f[target] else "fp" if flag else "fn" if f[target] else "tn"] += 1
    return {k:counts[k] for k in ("tp", "fp", "fn", "tn")}


def summary(frames):
    result = dict(n=len(frames), traps=sum(f["trap"]>0 for f in frames),
                  requests=sum(f["request"] for f in frames))
    for field in ("group", "alt"):
        groups = {}
        danger = segments([f for f in frames if f[field] != "A"], None)
        runs = segments(frames, field)
        for k in LABELS:
            subset = [f for f in frames if f[field] == k]
            heads = [r[0] for r in runs if r[0][field] == k]
            groups[k] = dict(frames=len(subset), hints=sum(f["hint"] for f in subset),
                             episodes=len(set(f["ep"] for f in subset)),
                             starts=outcomes(heads), actions=dict(Counter(f["action"] for f in subset)))
        check(sum(v["frames"] for v in groups.values())==len(frames), "Incomplete classification")
        result[field] = dict(classes=groups, danger=len(danger),
                             with_c=sum(any(f[field]=="C" for f in r) for r in danger))
    rolls = [dict(f, hurt=f["damage"]>0 if f["damage"] is not None else None)
             for f in frames if f["action"]=="roll"]
    result.update(rolls=len(rolls), cross=confusion(rolls,"early","crossed"),
                  enemy=confusion(rolls,"collision","contact"),
                  risk=confusion([f for f in rolls if f["hurt"] is not None],"unsafe","hurt"))
    return result


def main(out):
    out.mkdir(parents=True, exist_ok=False)
    runs = read(ROOT/"final.json")
    check(set(runs)=={a+"/"+b for a in ("independent","inherit")
                       for b in [*(f"train{i:02}" for i in range(1,9)), "det1","det2","sample1","sample2"]},
          "Incomplete manifest")
    episodes, frames = {}, []
    for key, run in runs.items():
        fs, episodes[key] = episode(key, run)
        frames.extend(fs)
        print(key, len(fs), flush=True)
    report = dict(episodes=episodes, source=sha(ROOT/"final.json"),
                  script=sha(Path(__file__)), modes={"all":summary(frames)})
    for mode in ("train", "det", "sample"):
        report["modes"][mode] = summary([f for f in frames if f["mode"]==mode])
    (out/"report.json").write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf8")
    data = json.dumps(frames, separators=(",",":"), allow_nan=False)
    (out/"frames.json").write_text(data, encoding="utf8")
    page = Path(__file__).with_suffix(".html").read_text(encoding="utf8")
    (out/"review.html").write_text(page.replace("__DATA__",data), encoding="utf8")
    clips = [f for f in frames if f["ep"]=="inherit/det2" and
             (160 <= f["step"] <= 170 or 207 <= f["step"] <= 217)]
    check(len(clips)==22, "Missing case frames")
    mini = page.replace("option selected>C","option>C").replace(
        "固定房双红","确定性回放 · 第 160–170、207–217 步")
    (out/"cases.html").write_text(mini.replace("__DATA__",json.dumps(clips)), encoding="utf8")
    print(json.dumps(report["modes"]["all"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    main(parser.parse_args().output)
