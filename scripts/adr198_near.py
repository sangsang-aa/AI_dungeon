"""Offline near-enemy stop audit. ADR-193 volleys supply geometry, never labels."""
import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np

from etg_gym.mpc import DT, RADIUS
from scripts import adr198_injury_review as old
from scripts.adr198_stop import check
from scripts.adr198_follow import motion, sweep, point

CAL = Path("artifacts/adr193_attack/run01/attack")
STOP = Path("artifacts/adr198_stop/check02")
H = .4
MODES = ("line", "fan", "turn", "early")


def episode(home):
    entry = old.read_json(home/"accepted.json")
    row = entry["row"]
    folder = home/str(entry["attempt"])
    wire = folder/"wire.jsonl"
    check(old.sha256_file(wire) == row["wire"], "wire mismatch")
    with wire.open(encoding="utf8") as f:
        frames = [o["raw"] for line in f if (o := json.loads(line))["kind"] == "recv"
                  and row["first"] <= o["raw"]["seq"] <= row["last"]]
    check(len(frames) == row["steps"]+1, "frame count")
    return frames, folder


def new_shots(prev, cur):
    before = {b["shot_id"]:b for b in prev["projectiles"]["items"] if "shot_id" in b}
    dt = cur["time"]-prev["time"]
    result = {}
    for b in cur["projectiles"]["items"]:
        if "shot_id" not in b:
            continue
        p = before.get(b["shot_id"])
        if p and p["source_id"] == b["source_id"]:
            residual = point(b)-point(p)-dt*np.array([p["vx"],p["vy"]])
            if np.linalg.norm(residual) <= .5:
                continue
        result.setdefault(b["source_id"], []).append(b)
    return result


def calibrate():
    events = old.read_json(CAL/"aim.json")["events"]
    samples = []
    for ep in range(1,4):
        frames, _ = episode(CAL/f"{ep-1:02}")
        for e in events:
            if e["episode"] != ep:
                continue
            i, uid = e["index"], e["actor"]
            fired = new_shots(frames[i-1], frames[i])[uid]
            check(frames[i]["seq"] == e["seq"] and len(fired) == e["pellets"], "wrong volley")
            h = max((x for x in e["history"] if x["prefire"]), key=lambda x:x["lag"])
            gun = next(x["gun"] for x in frames[i-h["lag"]]["room"]["enemies"] if x["actor_id"] == uid)
            v = np.array([[b["vx"],b["vy"]] for b in fired])
            scatter = (np.arctan2(v[:,1], v[:,0])-np.radians(e["angle"])+np.pi)%(2*np.pi)-np.pi
            turn = (np.radians(e["angle"]-gun["angle"])+np.pi)%(2*np.pi)-np.pi
            samples.append((h["lead"], np.linalg.norm(v,axis=1).mean(),
                            np.mean([b["radius"] for b in fired]), turn, scatter))
    check(len(samples) == 148, "expected ADR-193 sample")
    delay, speed, radius, turn = np.array([s[:4] for s in samples]).T
    owner = np.repeat(np.arange(len(samples)), [len(s[-1]) for s in samples])
    return dict(delay=delay, speed=speed, radius=radius, turn=turn, owner=owner,
                scatter=np.concatenate([s[-1] for s in samples]))


def intersections(paths, times, gun, elapsed, cal, mode):
    """[action, historical volley] swept disk intersections after modeled launch."""
    n = len(cal["delay"])
    idx = np.arange(n) if mode == "line" else cal["owner"]
    delay = np.maximum(cal["delay"][idx] - elapsed - (DT if mode == "early" else 0.), 0.)
    phi = np.radians(gun["angle"]) + np.zeros(len(idx))
    if mode != "line":
        phi += cal["scatter"]
    if mode in ("turn", "early"):
        phi += cal["turn"][idx]
    velocity = np.column_stack((np.cos(phi),np.sin(phi))) * cal["speed"][idx,None]
    radius = RADIUS + cal["radius"][idx]
    hits = np.zeros((len(paths), len(idx)), bool)
    for j, (start, end) in enumerate(zip(times,times[1:])):
        if end <= start or end < delay.min():
            continue
        vel = (paths[:,j+1]-paths[:,j])/(end-start)
        rel = paths[:,j,None]-point(gun) - velocity*(start-delay[:,None])
        v = vel[:,None] - velocity
        dot = lambda x,y: np.einsum("...i,...i->...", x,y)
        t = np.clip(-dot(rel,v)/np.maximum(dot(v,v),1e-12), np.maximum(0.,delay-start), end-start)
        delta = rel + t[...,None]*v
        hits |= (end >= delay) & (dot(delta,delta) <= radius**2)
    return hits if mode == "line" else np.logical_or.reduceat(hits, np.flatnonzero(np.r_[True,np.diff(idx)!=0]), axis=1)


def warning_sources(frames, j):
    raw = frames[j]
    sources = []
    for e in raw["room"]["enemies"]:
        g = e["gun"]
        if not g or g["prefire"] is not True:
            continue
        first = j
        while first:
            prev = next((p["gun"] for p in frames[first-1]["room"]["enemies"]
                         if p["actor_id"] == e["actor_id"]), None)
            if not prev or prev["prefire"] is not True:
                break
            first -= 1
        sources.append((e,raw["time"]-frames[first]["time"]))
    return sources


def predict(raw, sources, cal):
    """Snapshot + past elapsed times only. IDs kept for later verification."""
    room, p = raw["room"], point(raw["player"])
    times, paths = motion(p, np.array([room["base_x"],room["base_y"]]), 0., H)
    body = sweep(paths,times,room["enemies"]).min(axis=1)
    visible = sweep(paths,times,raw["projectiles"]["items"]).min(axis=1,initial=10.)
    distance = lambda x: float(np.linalg.norm(point(x)-p))
    guns = []
    for e, age in sources:
        g = e["gun"]
        guns.append(dict(id=e["actor_id"], body=distance(e), muzzle=distance(g), age=age,
                         hits={m:intersections(paths,times,g,age,cal,m).sum(1).tolist() for m in MODES}))
    guns.sort(key=lambda x:x["muzzle"])
    valid = (body>0)&(visible>0)
    return dict(center=min(map(distance, room["enemies"])), guns=guns,
                clear_walk=(np.flatnonzero(valid[1:])+1).tolist(),
                body=body.tolist(), visible=visible.tolist())


def receipts(frames, j, target):
    e = next(e for e in frames[j]["room"]["enemies"] if e["actor_id"] == target)
    for k in range(j+1,len(frames)):
        dt = frames[k]["time"] - frames[j]["time"]
        if dt > H+1e-8:
            break
        shots = new_shots(frames[k-1],frames[k]).get(target)
        if shots:
            velocity = np.sum([[b["vx"],b["vy"]] for b in shots], axis=0)
            angle = np.degrees(np.arctan2(velocity[1], velocity[0]))
            error = abs((angle-e["gun"]["angle"]+180.)%360.-180.)
            return dict(seq=frames[k]["seq"], lead=dt, count=len(shots), angle=float(angle),
                        warning_angle=e["gun"]["angle"], error=float(error))
    return None


def snapshot(frames, j, cal):
    return predict(frames[j], warning_sources(frames,j),cal)


def describe(x, allowed):
    near = [g for g in x["guns"] if g["muzzle"] < 2.]
    check(near, "missing prefire near muzzle")
    walks = sorted(set(allowed).intersection(x["clear_walk"]))
    best = {}
    for m in MODES:
        # Maximum per-gun count, not a probability or an independence assumption.
        counts = np.max([g["hits"][m] for g in x["guns"]], axis=0)
        better = [d for d in walks if counts[d] < counts[0]]
        best[m] = dict(stop=int(counts[0]), lower=better,
                       zero=[d for d in better if counts[d] == 0])
    return dict(near_body=x["center"] < 2., same=any(g["body"] < 2. for g in near),
                muzzle=near[0]["muzzle"], n_near=len(near), walks=walks, **best)


def collect(cal):
    prior = old.read_json(STOP/"summary.json")
    stops = {r["seq"]:r for r in old.read_json(STOP/"stops.json")}
    cases = old.read_json(STOP/"cases.json")
    starts = {q:k for k,v in prior["first_warnings"].items() for q in v["seq"]}
    pairs = {z["warning"]:z["control"] for z in prior["pairs"]}
    warned, moving = [], []
    for group, _, n in old.GROUPS:
        for ep in range(1,n+1):
            frames, folder = episode(old.ROOT/group/f"{ep-1:02}")
            trace = old.read_json(folder/"live.json")["trace"]
            lo = frames[0]["seq"]
            old.reconstruct_lock_button(lo, frames, trace)
            for j, raw in enumerate(frames[:-1]):
                q = raw["seq"]
                if q not in starts:
                    continue
                s = stops[q]
                check((group,ep,starts[q]) == (s["group"],s["episode"],s["result"])
                      and not s["invuln"] and trace[j][1] == 0 and trace[j][3] is not None, "bad stop")
                x = snapshot(frames,j,cal)
                control = pairs.get(q)
                if control is not None:
                    check(lo <= control < q and stops[control]["result"] == "clean", "bad control")
                new = receipts(frames,j,x["guns"][0]["id"])
                history = []
                if s["result"] == "hit":
                    k = j
                    while frames[k]["player"]["hp"] == raw["player"]["hp"]:
                        check(frames[k]["time"]-raw["time"] <= H and trace[k][1] == 0
                              and trace[k][3] is not None, "unexpected movement before hit")
                        state = x if k == j else snapshot(frames,k,cal)
                        h = stops[frames[k]["seq"]]
                        check(h["hit"]==s["hit"], "wrong receipt")
                        history.append(dict(seq=h["seq"],lead=h["lead"],p_stop=h["p_stop"],
                                            **describe(state,h["safe_walk"])))
                        k += 1
                    check(abs(frames[k]["time"]-raw["time"]-s["lead"])<1e-7, "misaligned lead")
                warned.append(dict(group=group,episode=ep,seq=q,result=s["result"],hit=s["hit"],
                                   history=history,
                                   lead=s.get("lead"), new=new, control=control, snapshot=x,
                                   earlier=snapshot(frames,control-lo,cal) if control is not None else None,
                                   **describe(x,s["safe_walk"])))
            for z in cases:
                if (z["group"],z["episode"]) != (group,ep) or z["action"] == 0:
                    continue
                j = z["seq"]-lo
                check(1 <= trace[j][1] == z["action"] <= 8 and trace[j][3] is not None
                      and frames[j+1]["player"]["hp"] < frames[j]["player"]["hp"], "bad walk")
                history = []
                for k in range(j,-1,-1):
                    if frames[j+1]["time"]-frames[k]["time"] > H+1.e-8:
                        break
                    x = snapshot(frames,k,cal)
                    history.append(dict(seq=frames[k]["seq"],lead=frames[j+1]["time"]-frames[k]["time"],
                                        action=trace[k][1],locked=trace[k][3] is None,
                                        near=any(g["muzzle"]<2 for g in x["guns"]),snapshot=x))
                moving.append(dict(id=z["case"],group=group,episode=ep,history=history))
    check(Counter(z["result"] for z in warned) == {"hit":8,"changed_hit":3,"changed":79}
          and len({z["seq"] for z in warned}) == len(starts) == 90 and len(moving)==7
          and sum(z["control"] is not None for z in warned)==7, "wrong populations")
    return warned,moving


def summarize(rows):
    result = {}
    for label in ("hit","changed_hit","changed"):
        group = [x for x in rows if x["result"] == label]
        result[label] = dict(n=len(group),same=sum(x["same"] for x in group),
                             near_body=sum(x["near_body"] for x in group),
                             matched=sum(bool(x["new"]) for x in group),
                             **{m:dict(positive=sum(x[m]["stop"]>0 for x in group),
                                       median=float(np.median([x[m]["stop"] for x in group])),
                                       lower=sum(bool(x[m]["lower"]) for x in group),
                                       zero=sum(bool(x[m]["zero"]) for x in group)) for m in MODES})
    return result


def run(out):
    out.mkdir(parents=True, exist_ok=False)
    hashes = old.read_json(STOP/"hashes.json")
    files = [Path(__file__), Path("scripts/adr198_follow.py"), CAL/"aim.json"]
    files += [STOP/f"{k}.json" for k in ("stops","summary","cases","hashes")]
    for i in range(3):
        home = CAL/f"{i:02}"
        files.extend([home/"accepted.json",home/str(old.read_json(home/"accepted.json")["attempt"])/"wire.jsonl"])
    hashes.update({str(p):old.sha256_file(p) for p in files})

    def verify():
        for p, h in hashes.items():
            check(old.sha256_file(Path(p)) == h, f"hash mismatch {p}")

    verify()
    cal = calibrate()
    rows,moving = collect(cal)
    summary = summarize(rows)
    verify()
    for name, obj in (("summary",summary),("warnings",rows),("walking",moving),("hashes",hashes)):
        old.write_new_json(out/f"{name}.json",obj)
    print(summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    run(parser.parse_args().out)
