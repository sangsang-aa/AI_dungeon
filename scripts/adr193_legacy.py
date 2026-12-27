"""Read-only launch and landing audit on ADR-192. No pellet IDs in legacy observations."""
from pathlib import Path
from math import hypot, dist
import argparse
import json
from scripts.adr176_action_audit import read, check, sha
from etg_gym.course_survival import project

ROOT = Path("artifacts/adr192_sides/run01/sides")


def xy(o):
    return o["x"], o["y"]


def enemies(raw):
    return raw["room"]["enemies"]


def nearest(raw):
    return min(dist(xy(raw["player"]),xy(e)) for e in enemies(raw))


def enemy_shots(raw):
    return [b for b in raw["projectiles"]["items"] if "course_id" not in b]


def fresh(prev,cur):
    dt = cur["time"]-prev["time"]
    old = enemy_shots(prev)
    return [b for b in enemy_shots(cur) if not any(
        hypot(b["vx"]-o["vx"],b["vy"]-o["vy"])<=.1 and
        dist(xy(b),(o["x"]+dt*o["vx"],o["y"]+dt*o["vy"]))<=.18 for o in old)]


def case(obs,r,roll):
    start = roll["seq"]-1
    launch = obs[start]
    check(launch["time"]==roll["start"],"wrong decision frame")
    _,geom = project(launch,red_count=3)
    g = geom[8+roll["dir"]]
    cross = min(e["seq"] for e in r["trap_events"] if e["roll"]==roll["roll"])
    end = roll["losses"][0]["seq"] if roll["hit"] else next(
        k for k in range(cross,r["last"]+1) if obs[k]["time"]>=roll["land"]+.2-1e-8)
    dead = bool(r["death"] and end==r["last"])
    bursts = []
    for k in range(start+1,end+1-int(dead)):
        shots = fresh(obs[k-1],obs[k])
        if len(shots)>=3:
            bursts.append(dict(seq=k,n=len(shots),nearest=round(min(dist(xy(o),xy(obs[k]["player"])) for o in shots),3)))
    frames = [obs[k] for k in range(start-3,start+1)]
    return dict(ep=roll["episode"],start=start,cross=cross,end=end,hit=roll["hit"],death_reset=dead,
                dir=roll["dir"],contact=roll["contact"],launch_dist=round(nearest(launch),3),
                cross_dist=round(nearest(obs[cross]),3),pre_end_dist=round(nearest(obs[end-1]),3),
                min_dist=round(min(nearest(obs[k]) for k in range(start,end+1-int(dead))),3),
                near_stationary_4=all(any(dist(xy(f["player"]),xy(e))<3 and hypot(e["vx"],e["vy"])<.1
                                           for e in enemies(f)) for f in frames),
                predicted_contact=bool(g[5]<=0),predicted_bullet=bool(g[4]<=0 or g[3]<=0),
                predicted_landing_gap=round(float(g[6]),3),bursts=bursts)


def report():
    rows = []
    landings = read(ROOT/"landings.json")
    for i,r in enumerate(read(ROOT/"audit.json")["rows"]):
        folder = ROOT/f"{i:02}"
        entry = read(folder/"accepted.json")
        wire = folder/str(entry["attempt"])/"wire.jsonl"
        check(sha(wire)==r["wire"]==entry["row"]["wire"],"wire changed")
        obs = {o["seq"]:o for line in wire.open(encoding="utf8") if (e:=json.loads(line))["kind"]=="recv"
               and r["first"]<=(o:=e["raw"])["seq"]<=r["last"]}
        rows.extend(case(obs,r,l) for l in landings if l["episode"]==i+1)
    check(len(rows)==40 and sum(r["hit"] for r in rows)==13,"landing count")
    summary = {}
    for name,hit in (("hurt",True),("clean",False)):
        group = [r for r in rows if r["hit"]==hit]
        summary[name] = dict(n=len(group),near_launch=sum(r["launch_dist"]<2 for r in group),
            near_during=sum(r["min_dist"]<2 for r in group),
            near_new_burst=sum(any(b["nearest"]<2 for b in r["bursts"]) for r in group),
            **{k:sum(r[k] for r in group) for k in ("near_stationary_4","predicted_contact",
                                                   "predicted_bullet","contact","death_reset")})
    return dict(summary=summary,rows=rows)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("output",type=Path)
    result=report()
    print(result["summary"])
    with parser.parse_args().output.open("x") as f:
        json.dump(result,f,indent=2)
