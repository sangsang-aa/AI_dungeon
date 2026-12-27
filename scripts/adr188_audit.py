"""Recheck actual roll contacts, HP, landing and goal hold without model inference."""
import argparse
import json
from pathlib import Path
from math import dist


def audit(root):
    frames = {r["seq"]:r for line in (root/"wire.jsonl").read_bytes().splitlines()
              if (r:=json.loads(line).get("recv"))}
    report = json.loads((root/"report.json").read_bytes())
    rows = report["result"]["rows"]
    results = []
    for row in rows:
        first, last = row["first"],row["last"]
        episode = [frames[i] for i in range(first,last+1)]
        positions = [(r["player"]["x"]-r["room"]["base_x"],r["player"]["y"]-r["room"]["base_y"]) for r in episode]
        start = last
        for i in reversed(range(1,len(episode))):
            r = episode[i]
            if (row["actions"][i-1]["action"] or r["player"]["rolling"]
                    or dist(positions[i],(11.25,16.625))>.75 or dist(positions[i],positions[i-1])>.051):
                break
            start = r["seq"]
        hold = episode[-1]["time"]-frames[start]["time"]
        clean = all(r["player"]["hp"]==3 for r in episode)
        stopped = hold>=.2-1e-6 and episode[-1]["time"]-episode[0]["time"]<=4.5
        launches = [r for r in episode if r["shot_probe"]["launch"]]
        touch = next((r for r in episode if r["course"]["crossings"]),None)
        item = dict(first=first,hold=round(hold,4),clean=clean,rolls=len(launches),
                    peak=round(max(y for x,y in positions)-16.625,4),
                    back=sum(a["action"]==5 for a in row["actions"]))
        if not row["wall"]:
            success = stopped and clean and not launches and all(not r["projectiles"]["count"] for r in episode)
        else:
            success = False
            if len(launches)==1 and touch:
                launch = launches[0]["shot_probe"]["launch"]
                ids = touch["course"]["crossings"]
                shots = [s for s in launch["shots"] if s["course_id"] in ids]
                assert {s["id"] for s in shots}==set(touch["shot_probe"]["crossed"])
                assert shots and touch["events"]["roll"]["crossed"] and touch["player"]["rolling"]
                land = next((r for r in episode if r["seq"]>touch["seq"] and not r["player"]["rolling"]),None)
                success = bool(land and stopped and clean and land["seq"]<=start)
                item.update(projectiles=ids,matched=touch["events"]["roll"]["matched"],
                            touch=touch["seq"],land=land["seq"] if land else None,
                            launch=launches[0]["seq"],gap=row["launch_gap"])
        item["success"] = success
        assert success==row["success"]
        results.append(item)
    assert len(results)==13
    return results


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("folder",type=Path)
    root = p.parse_args().folder
    results = audit(root)
    (root/"independent.json").write_text(json.dumps(results,indent=2))
    print(results)
