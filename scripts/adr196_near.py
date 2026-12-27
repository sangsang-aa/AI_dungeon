"""Independent accounting of actual reward and approaches, read-only."""
import argparse
from collections import Counter
import json
from math import hypot
from pathlib import Path
from scripts.adr176_action_audit import check, read, sha


def distance(p,room,gun):
    items = [e["gun"] if gun else e for e in room["enemies"]]
    check(all(items),"missing enemy or gun")
    return min(hypot(o["x"]-p["x"],o["y"]-p["y"]) for o in items)


def analyze(root,n):
    groups = {"body":Counter(),"muzzle":Counter()}
    totals = Counter()
    worst = 0.
    for i in range(n):
        home = root/"train"/f"{i:03}"
        meta = read(home/"accepted.json")
        r = meta["row"]
        folder = home/str(meta["attempt"])
        path = folder/"wire.jsonl"
        check(r["wire"]==sha(path),"changed wire")
        live = read(folder/"live.json")
        trace = live["trace"]
        with path.open(encoding="utf8") as f:
            frames = [e["raw"] for line in f if (e:=json.loads(line))["kind"]=="recv"
                      and r["first"]<=e["raw"]["seq"]<=r["last"]]
        check(len(frames)==len(trace)+1==r["steps"]+1,"frame count")
        origin = frames[0]["time"]
        totals.update(dict(steps=len(trace),rolls=r["rolls"],effective=r["effective"],
                           death=int(r["death"]),damage=r["damage"]))
        for (ack,action,reward,_),prev,cur in zip(trace,frames,frames[1:]):
            check(ack==cur["seq"]==prev["seq"]+1,"ack")
            dead = cur["events"]["death_count"]>prev["events"]["death_count"]
            p,q = prev["player"],cur["player"]
            mode = "roll" if p["rolling"] or action>=9 else "walk" if action else "stop"
            dt = cur["time"]-prev["time"]
            lost = p["hp"]-(0 if dead else q["hp"])
            expected = .1*min(dt,60-(prev["time"]-origin))-lost-3*dead
            worst = max(worst,abs(reward-expected))
            totals["seconds"] += dt
            totals["hits"] += int(lost>0)
            for name,c in groups.items():
                gun = name=="muzzle"
                if distance(p,prev["room"],gun)<2:
                    c["seconds"] += dt
                    c[mode+"_seconds"] += dt
                    if lost:
                        c["hits"] += 1
                        c[mode+"_hits"] += 1
                elif not dead and distance(q,cur["room"],gun)<2:
                    c["entries"] += 1
                    c[mode+"_entry"] += 1
                    if distance(q,prev["room"],gun)<2:
                        c[mode+"_sufficient"] += 1
                    else:
                        c["needs_source_motion"] += 1
    check(worst<1e-6,"extra reward found")
    return dict(n=n,max_reward_error=worst,totals=totals,**groups)


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    p.add_argument("n",type=int)
    args = p.parse_args()
    report = analyze(args.root,args.n)
    dest = args.root/f"near{args.n:03}.json"
    if dest.exists():
        check(read(dest)==report,"recount differs")
    else:
        with dest.open("x") as f:
            json.dump(report,f,indent=2,allow_nan=False)
    print(json.dumps(report))
