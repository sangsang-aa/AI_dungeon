"""Read-only half-episode exposure and row edge checks for ADR-192."""
from collections import Counter
import json
from pathlib import Path
import argparse

from etg_gym.mpc import PILOT_LOW, PILOT_HIGH
from scripts.adr176_action_audit import check, read, segments, sha


def coverage(obs, wave):
    first = wave.get("visible_seq", wave["seq"])
    axis = int(wave["side"] in (2,4))
    key = "xy"[axis]
    extent = (.4375,.5)[axis]
    start = obs[first]["time"]
    margins = []
    result = dict(slot=wave["slot"],side=wave["side"],seq=first)
    for seq in range(first,max(obs)+1):
        raw = obs[seq]
        if raw["time"]-start > .722:
            break
        course = raw.get("course")
        if not course:
            result["ended"] = seq
            break
        items = [p for p in raw["projectiles"]["items"] if "course_id" in p]
        if len(items)!=27:
            result["missing"] = dict(seq=seq,count=len(items),hits=course["hits"],crossings=course["crossings"])
            break
        coords = sorted(p[key]-raw["room"]["base_"+key] for p in items)
        gap = max(y-x for x,y in zip(coords,coords[1:]))
        margins.append(min(PILOT_LOW[axis]+extent-coords[0], coords[-1]+extent-PILOT_HIGH[axis],
                           extent-gap/2))
    check(margins and min(margins)>0,"initial edge gap")
    return dict(**result,samples=len(margins),margin=round(min(margins),5))


def group(path):
    totals = [Counter(seconds=0.,decisions=0,damage=0.,first_c=0,fired=0) for _ in range(2)]
    checks = []
    for i,r in enumerate(read(path/"audit.json")["rows"]):
        root = path/f"{i:02}"
        saved = read(root/"accepted.json")
        folder = root/str(saved["attempt"])
        wire = folder/"wire.jsonl"
        check(sha(wire)==r["wire"]==saved["row"]["wire"],"wire digest")
        obs = {o["seq"]:o for line in wire.open(encoding="utf8") if (e:=json.loads(line))["kind"]=="recv"
               and r["first"]<=(o:=e["raw"])["seq"]<=r["last"]}
        start = obs[r["first"]]["time"]
        check(len(obs)==r["steps"]+1 and abs(obs[r["last"]]["time"]-start-r["seconds"])<.001,"time")
        def part(seq):
            return totals[int(obs[seq]["time"]-start>=30)]
        totals[0]["seconds"] += min(r["seconds"],30)
        totals[1]["seconds"] += max(r["seconds"]-30,0)
        trace = read(folder/"live.json")["trace"]
        choices = [seq-1 for seq,_,_,v in trace if v is not None]
        check(len(choices)==r["decisions"],"decision count")
        for seq in choices:
            part(seq)["decisions"] += 1
        for loss in r["losses"]:
            part(loss["seq"])["damage"] += loss["amount"]
        firsts = [next(o["seq"] for o in seg if o["group"]=="C")
                  for seg in segments(read(folder/"pressure.json"),None) if any(o["group"]=="C" for o in seg)]
        check(len(firsts)==r["only_roll"],"first C")
        for seq in firsts:
            part(seq)["first_c"] += 1
        for wave in r.get("waves",[]):
            if wave["fire"]:
                part(wave["seq"])["fired"] += 1
                if "side" in wave:
                    checks.append(dict(episode=i+1,**coverage(obs,wave)))
    for t in totals:
        t["seconds"] = round(t["seconds"],3)
    return dict(halves=totals,edges=checks)


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("output",type=Path)
    p.add_argument("groups",nargs="+",type=Path)
    args = p.parse_args()
    report = {path.name:group(path) for path in args.groups}
    for key,x in report.items():
        print(key,x["halves"])
        if x["edges"]:
            print(len(x["edges"]),min(o["margin"] for o in x["edges"]),
                  [o for o in x["edges"] if "missing" in o or "ended" in o])
    with args.output.open("x") as out:
        json.dump(report,out,indent=2)
