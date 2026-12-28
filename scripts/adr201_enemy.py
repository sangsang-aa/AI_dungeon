"""Offline ADR-201. Keep receipt data and identity keys outside the observation."""
import argparse
from collections import Counter
from dataclasses import asdict
import hashlib
import json
from pathlib import Path

import numpy as np
import torch

from etg_gym.attack_obs import AttackPPO
from etg_gym.course_policy import decode
from etg_gym.course_survival import DIR, Survival, project
from etg_gym.enemy_state import VERSION, candidate_gaps, observe_enemies
from etg_gym.mpc import PILOT_HIGH, PILOT_LOW, SPEED

ROOT = Path("artifacts/adr196_ppo/run01")
STOP = Path("artifacts/adr198_stop/check02")
INJ = Path("artifacts/adr198_injury_review/review_20261227_173122/injuries.json")
MODEL = Path("artifacts/frozen/adr196-update32/update32.pt")
SHA = "323c30111f2155ae2cc7a1d61591fb7622fca9109206316cc7ebea1f4dc9280e"
GROUPS = (("sides",10), ("ordinary",10), ("attack",3))
WINDOW = .4


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def read(p):
    return json.loads(p.read_bytes())


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def dump(p, data):
    with p.open("x", encoding="utf8") as f:
        json.dump(data, f, allow_nan=False, indent=2)


def index(raw):
    enemies = raw["room"]["enemies"]
    ids = {e["actor_id"]:i for i,e in enumerate(enemies)}
    check(len(ids) == len(enemies) and None not in ids, "ambiguous source")
    return ids


def nearest(rows):
    return min(range(len(rows)), key=lambda k:rows[k].center)


def gun_near(row):
    return bool(row.gun and row.gun.prefire and row.gun.distance < 2)


def kind(action, free):
    return "lock" if not free else "stop" if action == 0 else "walk" if action <= 8 else "roll"


def window(frames, trace, j):
    """A clean control must remain in the same action family, up to the deadline."""
    family = kind(trace[j][1], trace[j][3] is not None)
    end = frames[j]["time"] + WINDOW
    changed = False
    for k in range(j, len(trace)):
        a, b = frames[k], frames[k+1]
        changed |= kind(trace[k][1], trace[k][3] is not None) != family
        if b["time"] <= end+1e-8 and b["player"]["hp"] < a["player"]["hp"]:
            return "changed_hit" if changed else "hit"
        if b["time"] >= end-1e-8:
            return "changed" if changed else "clean"
    return "tail"


def next_error(raw, later, action, k, k_next):
    """Receipt-side only. Compare predicted vs observed distance to the SAME actor."""
    check(0 <= action <= 8, "only free stop/walk")
    e = raw["room"]["enemies"][k]
    target = later["room"]["enemies"][k_next]
    check(e["actor_id"] == target["actor_id"], "owner mismatch")
    def xy(x):
        return np.array([x["x"], x["y"]])
    p = xy(raw["player"])
    dt = later["time"] - raw["time"]
    check(0 < dt <= .200001, "invalid game clock")
    base = np.array([raw["room"]["base_x"],raw["room"]["base_y"]])
    player = base + np.clip(p-base+DIR[action]*SPEED*dt, PILOT_LOW, PILOT_HIGH)
    enemy = xy(e) + dt*np.array([e["vx"],e["vy"]])
    pred = float(np.linalg.norm(enemy-player))
    observed = float(np.linalg.norm(xy(target)-xy(later["player"])))
    return dict(dt=dt, predicted=pred, observed=observed, residual=observed-pred,
                enemy_error=float(np.linalg.norm(xy(target)-enemy)),
                player_error=float(np.linalg.norm(xy(later["player"])-player)))


def detail(frames, trace, states, raw_index, j):
    raw, after = frames[j:j+2]
    a = trace[j][1]
    k = nearest(states[j])
    owner = raw["room"]["enemies"][k]["actor_id"]
    r = states[j][k]
    gaps = candidate_gaps(raw)[:,k]
    hist = []
    for t in range(j,-1,-1):
        lead = after["time"]-frames[t]["time"]
        if lead > WINDOW + 1e-8:
            break
        other = states[t][raw_index[t][owner]]
        hist.append(dict(seq=frames[t]["seq"],lead=lead,center=other.center,
                         approach=other.approach,near_prefire=gun_near(other),
                         action=trace[t][1],locked=trace[t][3] is None))
    peak = past_peak(frames, trace, states, raw_index, j, owner)
    return dict(state=asdict(r), history=hist[::-1], past_peak=peak, candidate_gap=gaps.tolist(),
                delta_now=(gaps-r.gap).tolist(),delta_stop=(gaps-gaps[0]).tolist(),
                chosen_gap=gaps[a].tolist(), chosen_change=(gaps[a]-r.gap).tolist())


def past_peak(frames, trace, states, raw_index, j, owner):
    """Diagnostic only. Use the current decision as time origin, never the receipt."""
    values = []
    for t in range(j, -1, -1):
        age = frames[j]["time"] - frames[t]["time"]
        if age > WINDOW + 1e-8:
            break
        speed = states[t][raw_index[t][owner]].approach
        if speed is not None and trace[t][3] is not None:
            values.append((speed, age, frames[t]["seq"]))
    if not values:
        return None
    speed, age, seq = max(values)
    return dict(speed=speed, age=age, seq=seq)


def near_controls(pool):
    selected = {}
    for r in pool:
        if (r["kind"] != "walk" or r["center"] >= 2 or r["invuln"] or r["outcome"] != "clean"):
            continue
        key = r["segment"]
        if key not in selected or r["center"] < selected[key]["center"]:
            selected[key] = r
    return list(selected.values())


def match(cases, controls):
    # A clean 0.4 s window can still belong to a later injury's action segment.
    used = {r["segment"] for r in cases}
    pairs = []
    for c in sorted(cases,key=lambda x:x["id"]):
        allowed = [r for r in controls if r["group"] == c["group"] and r["kind"] == c["kind"]
                   and r["segment"] not in used]
        best = min(allowed, key=lambda r:(r["episode"]!=c["episode"],abs(c["center"]-r["center"]),
                                         r["episode"],r["seq"]), default=None)
        if best:
            used.add(best["segment"])
        pairs.append((c,best))
    return pairs


def stats(rows):
    if not rows:
        return dict(n=0)
    q = lambda x: np.percentile(x,[10,50,90]).round(6).tolist()
    return dict(n=len(rows),segments=len({r["segment"] for r in rows}),
                approach=q([r["approach"] for r in rows if r["approach"] is not None])
                if any(r["approach"] is not None for r in rows) else None,
                closing=sum(r["approach"] is not None and r["approach"] > 1e-5 for r in rows),
                center=q([r["center"] for r in rows]),gap=q([r["gap"] for r in rows]),
                abs_error=q([abs(r["receipt"]["residual"]) for r in rows]),
                player_error=q([r["receipt"]["player_error"] for r in rows]),
                enemy_error=q([r["receipt"]["enemy_error"] for r in rows]),
                same=sum(r["same"] for r in rows),
                nearest_has_prefire=sum(r["nearest_gun"] for r in rows),
                sweep_equals_now=sum(abs(r["gap"]-r["sweep_stop"])<1e-5 for r in rows),
                outcomes=dict(Counter(r["outcome"] for r in rows)))


def load_episode(group, ep, hashes):
    home = ROOT/group/f"{ep-1:02}"
    acc = read(home/"accepted.json")
    folder = home/str(acc["attempt"])
    for p in (home/"accepted.json",folder/"live.json",folder/"wire.jsonl"):
        check(p in hashes, f"unverified: {p}")
    check(acc["model"] == SHA and acc["row"]["wire"] == hashes[folder/"wire.jsonl"], "wrong input")
    lo, hi = acc["row"]["first"], acc["row"]["last"]
    with (folder/"wire.jsonl").open(encoding="utf8") as f:
        frames = [o["raw"] for line in f if (o:=json.loads(line))["kind"]=="recv"
                  and lo <= o["raw"]["seq"] <= hi]
    trace = read(folder/"live.json")["trace"]
    check(len(frames)==len(trace)+1 and frames[0]["seq"]==lo, "trace mismatch")
    return acc, frames, trace


def episode(group, ep, net, hits, selected, hashes):
    acc, frames, trace = load_episode(group, ep, hashes)
    states = [observe_enemies(r) for r in frames]
    ids = [index(raw) for raw in frames]
    check(len(ids[0])==3 and all(x.keys()==ids[0].keys() for x in ids), "enemy roster changed")
    rows, losses, locks, button, lock = [], [], 0, 0, 0
    segment, previous = 0, None
    for j, (ack,a,_,choice) in enumerate(trace):
        raw, after = frames[j:j+2]
        q = raw["seq"]
        check(ack==q+1==after["seq"] and 0<after["time"]-raw["time"]<=.200001, "clock/seq")
        check((choice is None)==bool(lock), "lock mismatch")
        loss = raw["player"]["hp"]-after["player"]["hp"]
        h = hits.get((group,ep,ack))
        check(loss == (h["amount"] if h else 0), "loss mismatch")
        if h:
            losses.append(h["global_id"])
        family = kind(a,choice is not None)
        if previous != family:
            segment += 1
        previous = family
        if lock:
            check(a==lock, "direction changed under lock")
            locks += 1
        else:
            ctx,geo = project(raw,red_count=3)
            x = net.pack(raw,ctx,geo)
            check(tuple(x.shape)==(1,17,91), "old input shape changed")
            logits, _ = net(x)
            check(int(logits[0,:9 if button else 17].argmax()) == a, f"action mismatch {q}")
        if family in ("stop","walk"):
            k = nearest(states[j])
            r = states[j][k]
            owner = raw["room"]["enemies"][k]["actor_id"]
            case = selected.get((group,ep,q))
            if case:
                check(h and h["global_id"] == case and h["last_free"]["action"]==a, "wrong case")
            receipt = next_error(raw,after,a,k,ids[j+1][owner])
            rows.append(dict(group=group,episode=ep,seq=q,kind=family,action=a,id=case,
                             invuln=raw["player"]["invuln"],segment=f"{group}/{ep}/{segment}",
                             center=r.center,gap=r.gap,approach=r.approach,
                             same=any(z.center<2 and gun_near(z) for z in states[j]),
                             nearest_gun=gun_near(r),sweep_stop=float(geo[0,5]),
                             sweep_chosen=float(geo[a,5]),receipt=receipt,
                             outcome=window(frames,trace,j)))
        lock = decode(a)[0] if after["player"]["rolling"] else 0
        button = decode(a)[1]
    check(len(losses)==len(set(losses)), "duplicate injury")
    meta = dict(group=group,episode=ep,attempt=acc["attempt"],steps=len(trace),
                free=len(trace)-locks,losses=losses)
    return meta, rows


def expand(rows, hashes):
    by_episode = {}
    for r in rows:
        by_episode.setdefault((r["group"],r["episode"]),{})[r["seq"]] = r
    for (group,ep), subset in by_episode.items():
        _, frames, trace = load_episode(group, ep, hashes)
        lo = frames[0]["seq"]
        states = [observe_enemies(r) for r in frames]
        ids = [index(raw) for raw in frames]
        for seq, r in subset.items():
            r.update(detail(frames,trace,states,ids,seq-lo))


@torch.inference_mode()
def run(out):
    out.mkdir(parents=True, exist_ok=False)
    hashes = {Path(p):s for p,s in read(STOP/"hashes.json").items()
              if Path(p).name in {"accepted.json","wire.jsonl","live.json"}
              or Path(p) in (INJ, MODEL) or p.startswith("python/")}
    for p in (Path(__file__),Path("python/etg_gym/enemy_state.py"),STOP/"hashes.json",STOP/"summary.json"):
        hashes[p] = sha(p)

    def verify():
        for p,s in hashes.items():
            check(sha(p)==s, f"changed {p}")

    verify()
    check(hashes[MODEL]==SHA and INJ in hashes, "wrong source")
    torch.set_num_threads(1)
    net = AttackPPO(Survival()).eval().requires_grad_(False)
    net.load_state_dict(torch.load(MODEL,weights_only=True,map_location="cpu")["net"])
    hits = {(r["group"],r["episode"],r["hit_seq"]):r for r in read(INJ)}
    selected = {(g,ep,r["last_free"]["seq"]):r["global_id"] for (g,ep,_),r in hits.items()
                if r["subcategory"]=="chosen_predicted_safe"}
    records, rows = [], []
    for group,n in GROUPS:
        for ep in range(1,n+1):
            meta, batch = episode(group,ep,net,hits,selected,hashes)
            records.append(meta)
            rows.extend(batch)
    check(sum(e["steps"] for e in records)==20156 and sum(e["free"] for e in records)==18391
          and sorted(i for e in records for i in e["losses"])==list(range(1,28))
          and len(rows)==18204, "population mismatch")
    cases = [r for r in rows if r["id"]]
    check(Counter(r["kind"] for r in cases)=={"stop":8,"walk":7}, "case mismatch")
    pools = [r for r in rows if r["outcome"]=="clean" and not r["invuln"]]
    pairs = match(cases,pools)
    controls = [b for _,b in pairs if b]
    by_seq = {r["seq"]:r for r in rows}
    check(len(by_seq)==len(rows), "ambiguous sequence")
    earlier = []
    for item in read(STOP/"summary.json")["pairs"]:
        if item["control"] is None:
            continue
        c,w = (by_seq[item[name]] for name in ("control","warning"))
        check(c["outcome"]=="clean" and c["segment"]==w["segment"] and w["outcome"]=="hit",
              "invalid early pair")
        earlier.append(dict(id=item["id"],control=c,warning=w))
    check(len(earlier)==7, "missing same-segment controls")
    close = near_controls(pools)
    expand(cases + controls + close + [r[k] for r in earlier for k in ("control","warning")], hashes)
    steps = sum(e["steps"] for e in records)
    free = sum(e["free"] for e in records)
    summary = dict(version=VERSION,episodes=records,steps=steps,free=free,locked=steps-free,
                   damage=sum(r["amount"] for r in hits.values()), matched=len(controls))
    check(summary["damage"] == 13.5, "wrong total loss")
    for label,items in (("walking_cases",[r for r in cases if r["kind"]=="walk"]),
                        ("walking_controls",[r for r in controls if r["kind"]=="walk"]),
                        ("near_segments",close)):
        peaks = [r["past_peak"]["speed"] for r in items if r["past_peak"] is not None]
        summary[label] = dict(n=len(items),groups=dict(Counter(r["group"] for r in items)),
                              positive_now=sum((r["approach"] or 0)>1e-5 for r in items),
                              positive_past=sum(v>1e-5 for v in peaks),
                              peak_range_median=np.percentile(peaks,[0,50,100]).tolist() if peaks else None,
                              closer_144=sum(r["chosen_change"][0] < -1e-5 for r in items))
    for family in ("stop","walk"):
        summary[family] = {label:stats([r for r in subset if r["kind"]==family]) for label,subset in (
            ("injury",cases), ("control",controls),
            ("near_free",[r for r in rows if r["center"]<2 and not r["invuln"]]),
            ("near_clean",[r for r in pools if r["center"]<2]))}
    verify()
    dump(out/"near_controls.json",close)
    dump(out/"summary.json",summary)
    dump(out/"matched.json",[dict(case=a,control=b) for a,b in pairs])
    dump(out/"earlier.json",earlier)
    dump(out/"hashes.json",{str(p):s for p,s in hashes.items()})
    dump(out/"near.json",[r for r in rows if r["center"] < 2])
    print("23 episodes, 18391 legacy decisions reproduced, 27 hits,",len(controls),"controls")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,required=True)
    run(parser.parse_args().out)
