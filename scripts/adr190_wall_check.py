"""Offline pressure diagnostic only. No simulated frame enters the game or PPO."""
from argparse import ArgumentParser
from pathlib import Path
import json
import numpy as np

from scripts.adr176_action_audit import T, check, read, sha, trajectories, gaps
from scripts.adr180_wall import Y, HY, SAFE

WAVE = tuple(range(5,60,10))
SAFE_SEGMENT = (T[:-1]>=SAFE[0]) & (T[1:]<=SAFE[1])


def evaluate(r,height):
    room = r["room"]
    p = r["player"]
    x,y = room["base_x"],room["base_y"]
    paths = trajectories([p["x"]-x,p["y"]-y])
    def clearance(items):
        return gaps(paths,[[o["x"]-x,o["y"]-y,o["vx"],o["vy"],o["radius"]] for o in items])
    enemy = clearance(room["enemies"]).min(1)>0
    bullet = clearance(r["projectiles"]["items"])>0
    bullet[81:,SAFE_SEGMENT] = True
    base = enemy & bullet.all(1)
    # Path starts below the full-width row. Reject all unprotected overlaps.
    d = height-5*T-paths[:,:,1]
    overlap = (np.minimum(d[:,:-1],d[:,1:])<=HY) & (np.maximum(d[:,:-1],d[:,1:])>=-HY)
    overlap[81:,SAFE_SEGMENT] = False
    free = base & ~overlap.any(1)
    return bool(base[:81].any()),bool(free[:81].any()),bool((free[81:] & (d[81:,-1]<-HY)).any()),bool(free.any())


def audit(folder):
    entry = read(folder/"accepted.json")
    file = folder/str(entry["attempt"])/"wire.jsonl"
    check(sha(file)==entry["row"]["wire"],"wire changed")
    waves = {t:dict(start=t,samples=0,can_cross=0,only_roll=0,no_route=0) for t in WAVE}
    origin = None
    with file.open(encoding="utf8") as f:
        for line in f:
            e = json.loads(line)
            if e["kind"]!="recv":
                continue
            r = e["raw"]
            if r["seq"]<entry["row"]["first"]:
                continue
            if origin is None:
                origin = r["time"]
            now = r["time"]-origin
            p = r["player"]
            if p["rolling"] or p["invuln"] or p["dodge_cd"]>0:
                continue
            for t in WAVE:
                if not 0<=now-t<3:
                    continue
                height = Y+6-5*(now-t)
                distance = height-(p["y"]-r["room"]["base_y"])
                if not HY<distance<=HY+.722*5:
                    continue
                base,walk,cross,free = evaluate(r,height)
                a = waves[t]
                a["samples"] += 1
                a["can_cross"] += int(cross)
                a["only_roll"] += int(base and not walk and cross)
                a["no_route"] += int(not free)
    return list(waves.values())


if __name__=="__main__":
    p = ArgumentParser()
    p.add_argument("root",type=Path)
    a = p.parse_args()
    rows = [audit(a.root/f"{i:02}") for i in range(read(a.root/"report.json")["n"])]
    waves = [w for ep in rows for w in ep]
    summary = {k:sum(w[k]>0 for w in waves) for k in ("samples","can_cross","only_roll","no_route")}
    print(len(waves),summary)
    out = a.root/"wall_check.json"
    result = dict(waves=len(waves),summary=summary,episodes=rows)
    if out.exists():
        check(result==read(out),"changed offline check")
    else:
        out.write_text(json.dumps(result,indent=2))
