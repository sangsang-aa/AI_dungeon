"""Compare exposure to nearby enemy centers on the paired frozen-policy trials."""
import argparse
from collections import Counter
import hashlib
import json
from math import dist
from pathlib import Path
from statistics import mean

ROOT = Path("artifacts")
GROUPS = {"after": ROOT/"adr190_red/run01/after", "trap": ROOT/"adr191_trap/run01/trap"}


def read(path):
    return json.loads(path.read_bytes())


def distance(player, room):
    return min(dist((player["x"],player["y"]), (e["x"],e["y"])) for e in room["enemies"])


def episode(folder, row, model):
    entry = read(folder/"accepted.json")
    data = (folder/str(entry["attempt"])/"wire.jsonl").read_bytes()
    if entry["model"] != model or hashlib.sha256(data).hexdigest() != row["wire"]:
        raise ValueError("wire or weights changed")
    frames, actions = [], {}
    for e in map(json.loads,data.splitlines()):
        if e["kind"] == "send":
            a = e["request"]
            actions[a["seq"]] = a
        elif e["kind"] == "recv" and row["first"] <= e["raw"]["seq"] <= row["last"]:
            frames.append((e["raw"],e["at_ns"]))
    if len(frames) != row["steps"]+1:
        raise ValueError("frame count")
    steps = []
    stopped = 0.
    for (prev,_),(cur,_) in zip(frames,frames[1:]):
        p,q = prev["player"],cur["player"]
        room = prev["room"]
        dt = cur["time"]-prev["time"]
        if not (room["fixed"] and len(room["enemies"])==3 and 0<dt<=.200001 and cur["seq"]==prev["seq"]+1):
            raise ValueError("invalid transition")
        a = actions[cur["last_action_seq"]]
        mode = "roll" if a["roll"] or p["rolling"] else "walk" if a["move"] else "stop"
        stopped = stopped+dt if mode=="stop" else 0.
        dead = cur["events"]["death_count"]>prev["events"]["death_count"]
        loss = p["hp"]-(0 if dead else q["hp"])
        d = distance(p,room)
        new = distance(q,cur["room"]) if not dead else None
        # Did player motion alone cross the threshold if all enemies held still?
        frozen = distance(q,room) if not dead else None
        steps.append(dict(d=d,new=new,frozen=frozen,mode=mode,loss=loss,dt=dt,seq=cur["seq"],
                          start=a["roll"],move=a["move"],invuln=p["invuln"],stopped=round(stopped,4)))
    if (sum(s["loss"] for s in steps)!=row["damage"] or sum(s["start"] for s in steps)!=row["rolls"]
            or abs(sum(s["dt"] for s in steps)-row["seconds"])>.0001
            or abs(sum(s["dt"] for s in steps if not s["move"])-row["stop"])>.0001):
        raise ValueError("outcome mismatch")
    return steps,(frames[-1][1]-frames[0][1])*1e-9


def bucket(steps):
    seconds = sum(s["dt"] for s in steps)
    hits = sum(s["loss"]>0 for s in steps)
    return dict(seconds=round(seconds,3),hits=hits,per_min=round(60*hits/seconds,2) if seconds else None)


def group(root, model, layouts):
    rows = read(root/"audit.json")["rows"]
    if [r["sites"] for r in rows]!=layouts or len(rows)!=10:
        raise ValueError("layout mismatch")
    steps,wall,losses = [],[],[]
    for i,r in enumerate(rows):
        batch,elapsed = episode(root/f"{i:02}",r,model)
        steps.extend(batch)
        if not r["death"]:
            wall.append(elapsed)
        losses.extend(dict(episode=i+1,**s) for s in batch if s["loss"])
    report = dict(all=bucket(steps),wall_full_mean=round(mean(wall),3))
    for limit in (1.5,2,3):
        close = [s for s in steps if s["d"]<limit]
        entries = Counter()
        for s in steps:
            if s["new"] is not None and s["new"]<limit<=s["d"]:
                entries[s["mode"] if s["frozen"]<limit else "needs_enemy_motion"] += 1
        report[str(limit)] = dict(near=bucket(close),far=bucket([s for s in steps if s["d"]>=limit]),
                                  entries=dict(entries),modes={m:bucket([s for s in close if s["mode"]==m])
                                                               for m in ("walk","stop","roll")})
    return dict(summary=report,losses=losses)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("output",type=Path)
    out=parser.parse_args().output
    ref=read(GROUPS["after"]/"report.json")
    results={k:group(v,ref["model"],[r["sites"] for r in ref["rows"]]) for k,v in GROUPS.items()}
    print(json.dumps({k:r["summary"] for k,r in results.items()},indent=2))
    with out.open("x") as f:
        json.dump(results,f,indent=2)
