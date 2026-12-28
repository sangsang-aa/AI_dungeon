"""Offline only. Separate pre-action predictions from post-action contact geometry."""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
from statistics import median

import numpy as np

from etg_gym.course_survival import OFFSETS, TIMES_ALL, project
from etg_gym.damage_probe import DamageAudit
from etg_gym.enemy_state import candidate_gaps, observe_enemies
from etg_gym.mpc import PILOT_LOW, PILOT_HIGH, RADIUS
from scripts.adr201_enemy import (check, dump, index, kind, load_episode, next_error,
                                  read, sha, window)
from scripts.adr204_damage import DIGEST, MODEL, PLUGIN, plan

ROOT = Path("artifacts/adr204_damage/live01")
CASE = ("sides2", 3469)
OLD = Path("artifacts/adr201_enemy/check03")


def box_values(box):
    lo, size = (np.asarray(box[k], dtype=float) for k in ("min", "size"))
    check(lo.shape == size.shape == (2,) and np.all(np.isfinite([lo, size]))
          and np.all(size > 0), "invalid box")
    return lo + size/2, size/2


def shape_check(contact, radius):
    """Instantaneous contact only. The box centers are not the game snapshot centers."""
    pc, ph = box_values(contact["player_box"])
    ec, eh = box_values(contact["source_box"])
    delta = np.abs(ec-pc)
    gap = delta - (ph+eh)
    common = np.minimum(pc+ph, ec+eh) - np.maximum(pc-ph, ec-eh)
    distance = float(np.linalg.norm(delta))
    return dict(player_center=pc.tolist(), enemy_center=ec.tolist(), axis_gap=gap.tolist(),
                overlap=np.maximum(0, common).tolist(), touching=bool(np.all(gap <= 0)),
                center_distance=distance, original_radii_gap=distance-radius-RADIUS,
                width_radii_gap=float(distance-ph[0]-eh[0]))


def sweep(delta, radius):
    """Distance to the closest point along the piecewise linear relative path."""
    r, v = delta[:-1], np.diff(delta, axis=0)
    t = np.clip(-(r*v).sum(1)/np.maximum((v*v).sum(1), 1.e-12), 0, 1)
    sep = np.linalg.norm(r + t[:, None]*v, axis=1) - radius
    j = int(sep.argmin())
    return float(sep[j]), float(TIMES_ALL[j] + t[j]*(TIMES_ALL[j+1]-TIMES_ALL[j]))


def prediction(raw, actor, a):
    check(1 <= a <= 8, "expected walk")
    k = index(raw)[actor]
    room, p = raw["room"], raw["player"]
    origin = np.array([p["x"]-room["base_x"], p["y"]-room["base_y"]])
    travel = (origin+OFFSETS[a,:21]).clip(PILOT_LOW, PILOT_HIGH)-origin
    enemies = observe_enemies(raw)
    gaps = []
    for r, e in zip(enemies, room["enemies"], strict=True):
        delta = [r.dx,r.dy] + TIMES_ALL[:21,None]*[e["vx"],e["vy"]] - travel
        gaps.append(sweep(delta, r.radius+RADIUS))
    original = float(project(raw, red_count=3)[1][a,5])
    check(abs(np.clip(min(g[0] for g in gaps), -1, 4)-original) < 1e-6, "sweep drift")
    r = enemies[k]
    return dict(center=r.center, offset=[r.dx,r.dy], approach=r.approach,
                original=original, source_gap=gaps[k][0], closest_s=gaps[k][1],
                future=candidate_gaps(raw)[a,k].tolist(), radius=r.radius)


def clean_window(frames, trace, j):
    if window(frames,trace,j) != "clean":
        return False
    end = frames[j]["time"] + .4
    for k in range(j+1, len(frames)):
        row = frames[k]
        if any(e["kind"] in ("damaged", "contact") for e in row["damage_probe"]["events"]):
            return False
        if row["time"] >= end-1.e-8:
            return True
    return False


def select(rows):
    # At most one sample per free walking segment. Always exclude the case segment.
    excluded = {r["segment"] for r in rows if r["case"]}
    selected = {}
    for r in rows:
        if not r["clean"] or r["segment"] in excluded:
            continue
        key = r["segment"]
        if key not in selected or r["center"] < selected[key]["center"]:
            selected[key] = r
    return list(selected.values())


def load(name):
    folder = ROOT/name
    accepted = read(folder/"accepted.json")
    path = folder/"wire.jsonl"
    check(sha(path)==accepted["wire"], "changed wire")
    with path.open(encoding="utf8") as f:
        frames = [e["raw"] for line in f if (e:=json.loads(line))["kind"]=="recv"
                  and accepted["first"] <= e["raw"]["seq"] <= accepted["last"]]
    trace = read(folder/"live.json")["trace"]
    check(len(frames)==len(trace)+1==accepted["steps"]+1, "inconsistent length")
    audit = DamageAudit(frames[0])
    losses = Counter()
    paid = 0.
    case = None
    for j, (q,a,_,choice) in enumerate(trace):
        raw, after = frames[j:j+2]
        check(q==after["seq"]==raw["seq"]+1 and 0 < after["time"]-raw["time"] <= .200001,
              "clock or seq")
        for loss in audit.step(after):
            paid += loss.amount
            check(loss.source is not None, "missing identity")
            losses[loss.source.kind] += 1
            if loss.source.kind != "enemy_body_contact":
                continue
            events = [e for e in after["damage_probe"]["events"] if e["call"]==loss.call]
            check((name,q)==CASE and case is None and choice is not None and a==2
                  and [e["kind"] for e in events]==["contact","damaged"]
                  and all(e["action"]==after["last_action_seq"]==183 for e in events)
                  and events[1]["category"]=="Collision" and loss.amount==.5, "wrong event")
            case = (j, loss.source.actor, events[0])
    check(paid==accepted["damage"], "wrong episode total")
    return frames, trace, losses, case


def scan(name,frames,trace,case):
    target = case[1] if case else None
    rows, segment, detail = [], 0, None
    for j,(q,a,_,choice) in enumerate(trace):
        raw, later = frames[j:j+2]
        if kind(a, choice is not None) != "walk":
            segment += 1
            continue
        if raw["player"]["invuln"]:
            continue
        enemies = observe_enemies(raw)
        k = min(range(len(enemies)), key=lambda i:enemies[i].center)
        if target is not None and enemies[index(raw)[target]].center < 2:
            k = index(raw)[target]
        actor = raw["room"]["enemies"][k]["actor_id"]
        if enemies[k].center >= 2:
            continue
        pred = prediction(raw, actor, a)
        err = next_error(raw,later,a,k,index(later)[actor])
        events = later["damage_probe"]["events"]
        row = dict(trial=name, seq=raw["seq"], actor=actor, move=a, segment=f"{name}/{segment}",
                   same=actor==target, case=(name,q)==CASE, clean=clean_window(frames,trace,j),
                   step_clear=not any(e["kind"] in ("damaged","contact") for e in events)
                   and raw["player"]["hp"]==later["player"]["hp"], motion=err, **pred)
        rows.append(row)
        if row["case"]:
            check(j==case[0] and row["same"] and abs(pred["original"]-.66729325)<1e-6,
                  "case misaligned")
            contact = case[2]
            boxes = shape_check(contact, pred["radius"])
            check(boxes["touching"], "unexplained box separation")
            detail = dict(decision=row, event=contact, at_contact=boxes,
                          event_delay=contact["time"]-raw["time"])
    return rows, detail


def historical():
    """Reproduce ADR-201 controls. These have HP records but no direct contact stream."""
    hashes = {Path(p):s for p,s in read(OLD/"hashes.json").items()}
    controls = []
    loaded = {}
    for sample in read(OLD/"near_controls.json"):
        key = sample["group"],sample["episode"]
        if key not in loaded:
            check(key[0] in ("ordinary","attack","sides"), "unapproved group")
            acc, frames, trace = load_episode(*key, hashes)
            loaded[key] = frames, trace
        frames, trace = loaded[key]
        j = sample["seq"] - frames[0]["seq"]
        raw, later = frames[j:j+2]
        check(window(frames,trace,j)=="clean" and not raw["player"]["invuln"]
              and trace[j][1]==sample["action"] and trace[j][3] is not None, "control drift")
        rows = observe_enemies(raw)
        k = min(range(len(rows)), key=lambda i:rows[i].center)
        actor = raw["room"]["enemies"][k]["actor_id"]
        pred = prediction(raw,actor,sample["action"])
        err = next_error(raw,later,sample["action"],k,index(later)[actor])
        check(pred["center"]==sample["center"]<2 and pred["original"]==sample["sweep_chosen"]
              and err==sample["receipt"], "old metric drift")
        controls.append(dict(seq=raw["seq"],segment=sample["segment"],actor=actor,motion=err,**pred))
    check(len({x["segment"] for x in controls})==len(controls)==5,"wrong historical controls")
    return controls


def run(out):
    out.mkdir(parents=True,exist_ok=False)
    setup = read(ROOT/"setup.json")
    check(setup["model"]==sha(MODEL)==DIGEST and setup["dll"]==PLUGIN and setup["plan"]==plan(),
          "wrong inputs")
    evidence = [ROOT/"setup.json", ROOT/"report.json", Path(__file__), MODEL,
                OLD/"near_controls.json",OLD/"hashes.json"]
    for trial in setup["plan"]:
        evidence.extend(ROOT/trial["name"]/f for f in ("accepted.json","wire.jsonl","live.json"))
    hashes = {str(p):sha(p) for p in evidence}
    hashes.update({p:h for p,h in read(OLD/"hashes.json").items()
                   if Path(p).name in ("wire.jsonl","live.json","accepted.json")})
    dump(out/"hashes.json",hashes)
    check(all(sha(Path(p))==h for p,h in hashes.items()), "changed recordings")
    rows, steps, losses, case = [], 0, Counter(), None
    for trial in setup["plan"]:
        name = trial["name"]
        frames, trace, count, event = load(name)
        steps += len(trace)
        losses.update(count)
        samples, detail = scan(name,frames,trace,event)
        rows.extend(samples)
        if detail:
            case = detail
    check(steps==4922 and losses=={"enemy_body_contact":1,"enemy_bullet":2,"trap_bullet":3}
          and case is not None, "population drift")
    controls = select(rows)
    hit = case["decision"]
    neighbors = [r for r in rows if r["same"] and r["step_clear"]]
    old = historical()
    def stats(pool):
        return dict(n=len(pool), closer=sum(r["center"]<hit["center"] for r in pool),
                    min_distance=min((r["center"] for r in pool),default=None),
                    median_abs_error=median(abs(r["motion"]["residual"]) for r in pool) if pool else None)
    report = dict(steps=steps,losses=losses,case=case,near_free_walks=len(rows),
                  historical=stats(old), historical_rows=old,
                  same_actor=stats([r for r in controls if r["same"]]),
                  other_actors=stats([r for r in controls if not r["same"]]),
                  same_actor_clear_steps=stats(neighbors), controls=controls,
                  nearest_same_step=min(neighbors,key=lambda r:r["center"],default=None))
    check(all(sha(Path(p))==h for p,h in hashes.items()), "changed inputs")
    dump(out/"walks.json",rows)
    dump(out/"summary.json",report)
    print(json.dumps({k:v for k,v in report.items() if k not in ("controls","historical_rows")},indent=2))


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out",required=True,type=Path)
    run(parser.parse_args().out)
