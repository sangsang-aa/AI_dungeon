"""ADR-198. Offline roll continuations, separate launch and observed landing origins."""
import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np

from etg_gym.mpc import DIR, SPEED, DT, RADIUS, PILOT_LOW, PILOT_HIGH
from etg_gym.roll_prediction import DURATION
from scripts import adr198_injury_review as old
from scripts.adr198_joint import endpoints, point, check

JOINT = Path("artifacts/adr198_joint/check02")
WINDOW = .2


def motion(start, base, delay, duration):
    """Nine paths. Break at the exact instant either axis reaches a wall."""
    v = DIR.astype(float) * SPEED
    walls = base + np.where(v > 0, PILOT_HIGH, PILOT_LOW)
    reach = (walls - start) / np.where(abs(v) > 1.e-9, v, 1.)
    times = np.unique(np.r_[0., delay, duration, np.clip(delay + reach[abs(v)>1.e-9], delay, duration)])
    paths = start + np.maximum(times - delay, 0)[None, :, None] * v[:, None]
    return times, np.clip(paths, base + PILOT_LOW, base + PILOT_HIGH)


def sweep(paths, times, items):
    """Continuous minimum surface clearance for each path and object."""
    if not items:
        return np.empty((len(paths), 0))
    b = np.array([[x[k] for k in ("x", "y", "vx", "vy", "radius")] for x in items], float)
    rel = paths[:, :, None] - (b[:, :2] + times[:, None, None]*b[:, 2:4])
    a, d = rel[:, :-1], np.diff(rel, axis=1)
    dot = lambda u, v: np.einsum("...i,...i->...", u, v)
    f = np.clip(-dot(a, d) / np.maximum(dot(d, d), 1e-12), 0., 1.)
    gap = np.linalg.norm(a + f[..., None]*d, axis=-1) - b[:, 4] - RADIUS
    check(np.isfinite(gap).all(), "nonfinite clearance")
    return gap.min(axis=1)


def gun_lines(enemies, positions):
    lines = []
    for e in enemies:
        g = e["gun"]
        if not g or g["prefire"] is not True:
            continue
        t = np.radians(g["angle"])
        c, s = np.cos(t), np.sin(t)
        lines.append(dict(actor=e["actor_id"],
                          along_lateral=((positions - point(g)) @ np.array([[c,-s],[s,c]])).tolist()))
    return lines


def calculate(raw, start, offset, delay=0.):
    """Takes only one snapshot. No access to measured actions, contacts or injuries."""
    room = raw["room"]
    base = np.array([room["base_x"], room["base_y"]])
    enemies, shots = room["enemies"], raw["projectiles"]["items"]
    times, paths = motion(start, base, delay, WINDOW)
    t = times + offset
    gap = sweep(paths, t, shots)
    bullet = gap.min(axis=1, initial=10.)
    body = sweep(paths, t, enemies).min(axis=1)
    xy = np.stack([point(e) + t[-1]*np.array([e["vx"], e["vy"]]) for e in enemies])
    center_end = np.linalg.norm(paths[:, -1, None]-xy, axis=-1).min(axis=1)
    stationary = np.broadcast_to(start, (1, 2, 2))
    instant = np.array([offset, offset])
    initial = sweep(stationary, instant, shots).min(initial=10.)
    initial_body = sweep(stationary, instant, enemies).min()
    if len(shots):
        b = shots[gap[0].argmin()]
        source = "trap" if "course_id" in b else "enemy"
        sid = b.get("course_id", b.get("shot_id"))
    else:
        source, sid = None, None
    ok = (body > 0) & (bullet > 0)
    return dict(stop=bool(ok[0]), walks=(np.flatnonzero(ok[1:])+1).tolist(),
                initial_bullet=float(initial), initial_body=float(initial_body), bullet=bullet.tolist(), body=body.tolist(),
                center_end=center_end.tolist(), prefire=gun_lines(enemies, np.vstack((start, paths[:, -1]))),
                nearest_source=source, nearest_id=sid)


def forecast(raw, record):
    starts, centers = endpoints(raw)
    shots = raw["projectiles"]["items"]
    old_gap = sweep(np.repeat(starts[:, None], 2, axis=1), np.array([DURATION, .94]), shots)
    previous = np.clip(old_gap.min(axis=1, initial=10.), -1, 4)
    np.testing.assert_allclose(previous, np.asarray(record["roll_geom"])[:, 0], atol=1e-5)
    np.testing.assert_allclose(centers, record["all_centers"], atol=1e-5)
    result = []
    for k, start in enumerate(starts):
        now = calculate(raw, start, DURATION)
        late = calculate(raw, start, DURATION, DT)
        result.append(dict(action=k+9, old_after=float(previous[k]), old_pass=k+9 in record["safe"],
                           center=float(centers[k]), immediate=now, delayed=late))
    return result


def classify(z):
    m = z["immediate"]
    if m["stop"]:
        return "hold_clear"
    if m["initial_bullet"] <= 0:
        return "initial_bullet"
    if m["initial_body"] <= 0:
        return "initial_body"
    return "walk_clear" if m["walks"] else "no_straight_walk"


def realized(frames, trace, i, j, record, selected):
    launch, land = frames[i], frames[j]
    check(trace[i][1] == record["action"] and trace[i][3] is not None, "wrong launch")
    check(all(trace[k][3] is None for k in range(i+1, j)) and trace[j][3] is not None,
          "wrong release")
    check(not land["player"]["rolling"] and frames[j-1]["player"]["rolling"], "landing mismatch")
    deadline = land["time"] + WINDOW
    check(frames[-1]["time"] >= deadline - 1e-8, "short follow-up")
    k = j
    while frames[k]["time"] < deadline - 1e-8:
        k += 1
    actions = [x[1] for x in trace[j:k]]
    losses = [b["seq"] for a, b in zip(frames[i:k], frames[i+1:k+1])
              if b["time"] <= deadline + 1e-8 and a["player"]["hp"] > b["player"]["hp"]]
    check(losses == record["hit_seq"], "damage mismatch")
    observed = calculate(land, point(land["player"]), 0.)
    m = selected["immediate"]
    key = "course_id" if m["nearest_source"] == "trap" else "shot_id"
    present = m["nearest_id"] is not None and any(
        b.get(key) == m["nearest_id"] for b in land["projectiles"]["items"])
    return dict(first=actions[0], actions=actions, held=not any(actions),
                invuln=land["player"]["invuln"], launch_nearest_id_present=present,
                duration=land["time"]-launch["time"], recheck=observed)


def reroll(frames, i, j, next_row, actual, selected):
    if actual["first"] < 9:
        check(next_row is None, "unexpected launch on release")
        return None
    land = frames[j]
    check(next_row and next_row["action"] == actual["first"] and next_row["seq"] == land["seq"],
          "second roll not found")
    number = land["events"]["roll"]["id"] + 1
    end = j + next_row["land_seq"] - land["seq"]
    check(end > j + 1 and frames[j+1]["player"]["rolling"], "second roll not executed")
    crossed, times = [], []
    original_slot = (frames[i].get("course") or {}).get("slot")
    m = selected["immediate"]
    for idx in range(j+1, end+1):
        prev, cur = frames[idx-1], frames[idx]
        ev = cur["events"]["roll"]
        check(ev["id"] == number, "roll ID mismatch")
        course = cur.get("course") or {}
        was = prev.get("course") or {}
        previous = set(was.get("crossings", [])) if course.get("slot") == was.get("slot") else set()
        new = set(course.get("crossings", [])) - previous
        if new:
            check(ev["crossed"], "trap crossing missing roll flag")
            times.append(cur["time"]-land["time"])
            crossed.extend((course["slot"], sid) for sid in sorted(new))
    return dict(seq=land["seq"], action=next_row["action"], end_seq=next_row["land_seq"],
                trap_crossings=crossed, first_cross_s=min(times, default=None),
                same_trap=m["nearest_source"] == "trap" and (original_slot, m["nearest_id"]) in crossed,
                clean=next_row["clean"], hit_ids=next_row["hit_ids"], contact=next_row["contact"])


def brief(z):
    now, late = z["immediate"], z["delayed"]
    return dict(action=z["action"], old_after=z["old_after"], old_pass=z["old_pass"],
                category=classify(z), first_gap=now["initial_bullet"], stop_gap=now["bullet"][0],
                walks=now["walks"], delayed=late["walks"], source=now["nearest_source"],
                center=z["center"], guns=len(now["prefire"]))


def summarize(items):
    return dict(n=len(items), categories=dict(Counter(z["category"] for z in items)),
                any_walk=sum(bool(z["walks"]) for z in items),
                delayed_walk=sum(bool(z["delayed"]) for z in items),
                old_after_risk=sum(z["old_after"] <= 0 for z in items),
                guns=sum(z["guns"] > 0 for z in items), near=sum(z["center"] < 2 for z in items))


def report(rows):
    all_paths = [brief(z) for r in rows for z in r["paths"]]
    alternate, controls, chosen = [], [], []
    for r in rows:
        z = brief(r["paths"][r["action"]-9])
        v = r["actual"]
        z.update(seq=r["seq"], hits=r["hit_ids"], contact=r["contact"], clean=r["clean"],
                 after_land=r["after_land"], first=v["first"], actions=v["actions"],
                 held=v["held"], invuln=v["invuln"], id_present=v["launch_nearest_id_present"],
                 observed_stop_gap=v["recheck"]["bullet"][0], observed_stop=v["recheck"]["stop"],
                 observed_walks=v["recheck"]["walks"], reroll=v["reroll"])
        chosen.append(z)
        if z["old_after"] <= 0 and r["clean"]:
            controls.append(z)
        if r["hit_ids"]:
            for a in r["alt_rolls"]:
                alternate.append(dict(**brief(r["paths"][a-9]), seq=r["seq"], hits=r["hit_ids"]))
    check(len(all_paths) == 1496 and len(controls) == 9 and len(alternate) == 12
          and {z["hits"][0] for z in alternate} == {1,5,6,17}, "scope mismatch")
    chains = [z for z in chosen if z["reroll"]]
    return dict(all_paths=summarize(all_paths), old_pass=summarize([z for z in all_paths if z["old_pass"]]),
                rerolls=chains, held=sum(z["held"] for z in chosen),
                alternative=summarize(alternate), alternatives=alternate, control=summarize(controls),
                controls=controls, chosen=summarize(chosen),
                hit=summarize([z for z in chosen if z["hits"]]),
                chosen_risk=[z for z in chosen if z["hits"] or z["category"] != "hold_clear"])


def run(out):
    out.mkdir(parents=True, exist_ok=False)
    hashes = old.read_json(JOINT / "hashes.json")
    for p in (JOINT/"hashes.json", JOINT/"rolls.json", Path(__file__)):
        hashes[str(p)] = old.sha256_file(p)

    def verify():
        for p, digest in hashes.items():
            check(old.sha256_file(Path(p)) == digest, f"hash mismatch {p}")

    verify()
    records = old.read_json(JOINT / "rolls.json")
    rows = []
    for group, _, n in old.GROUPS:
        for ep in range(1, n+1):
            home = old.ROOT / group / f"{ep-1:02}"
            acc = old.read_json(home / "accepted.json")
            folder = home / str(acc["attempt"])
            trace = old.read_json(folder / "live.json")["trace"]
            lo, hi = acc["row"]["first"], acc["row"]["last"]
            with (folder / "wire.jsonl").open(encoding="utf8") as f:
                frames = [o["raw"] for line in f if (o := json.loads(line))["kind"] == "recv"
                          and lo <= o["raw"]["seq"] <= hi]
            old.reconstruct_lock_button(lo, frames, trace)
            batch = [r for r in records if (r["group"], r["episode"]) == (group, ep)]
            by_seq = {r["seq"]:r for r in batch}
            check(len(batch) == len(by_seq) == acc["row"]["rolls"], "roll inventory")
            for r in batch:
                i, j = r["seq"] - lo, r["land_seq"] - lo
                paths = forecast(frames[i], r)
                actual = realized(frames, trace, i, j, r, paths[r["action"]-9])
                actual["reroll"] = reroll(frames, i, j, by_seq.get(r["land_seq"]), actual, paths[r["action"]-9])
                keys = ("group", "episode", "seq", "action", "land_seq", "hit_ids", "alt_rolls",
                        "after_land", "contact", "clean")
                rows.append(dict(**{k:r[k] for k in keys}, paths=paths, actual=actual))
    check(len(rows) == len({(r["group"], r["episode"], r["seq"]) for r in rows}) == 187,
          "wrong roll count")
    result = report(rows)
    verify()
    for name, obj in (("summary", result), ("rows", rows), ("hashes", hashes)):
        old.write_new_json(out / f"{name}.json", obj)
    print(result["alternative"], result["control"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    run(parser.parse_args().out)
