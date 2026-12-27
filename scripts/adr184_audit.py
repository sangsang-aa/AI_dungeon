"""Independent check of the recorded projectile at launch and actual crossing."""
from pathlib import Path
import json
import math

root = Path("artifacts/adr184_ppo/live02")
frames = {r["seq"]:r for line in (root/"wire.jsonl").read_bytes().splitlines()
          if (r:=json.loads(line).get("recv"))}
rows = json.loads((root/"report.json").read_bytes())["result"]["rows"]
checks = []
for row in rows:
    first, last = row["first"],row["last"]
    episode = [frames[i] for i in range(first,last+1)]
    assert all(r["player"]["hp"]==3 for r in episode)
    end = frames[last]
    positions = [(r["player"]["x"]-r["room"]["base_x"],r["player"]["y"]-r["room"]["base_y"]) for r in episode]
    start = last
    for i in reversed(range(1,len(episode))):
        r = episode[i]
        if (row["actions"][i-1]["action"] or r["player"]["rolling"]
                or math.dist(positions[i],(11.25,16.625))>.75 or math.dist(positions[i],positions[i-1])>.051):
            break
        start = r["seq"]
    hold = end["time"]-frames[start]["time"]
    assert hold>=.2-1e-6
    if not row["wall"]:
        assert all(r["events"]["roll"]["id"]==0 and not r["projectiles"]["count"] for r in episode)
        continue
    launch, = (r["shot_probe"]["launch"] for r in episode if r["shot_probe"]["launch"])
    touch = next(r for r in episode if r["course"]["crossings"])
    identity, = touch["course"]["crossings"]
    shot, = (q for q in launch["shots"] if q["course_id"]==identity)
    assert touch["shot_probe"]["crossed"]==[shot["id"]] and touch["events"]["roll"]["crossed"]
    assert touch["player"]["rolling"] and end["events"]["roll"]["id"]==1
    assert not end["player"]["rolling"]
    gap = shot["box"][0][1]-launch["player"][0][1]
    eta = (gap-.5)/-shot["body"][1]
    assert eta>.4 and shot["id"] not in launch["incoming"]
    checks.append(dict(first=first,shot=identity,probe=shot["id"],gap=gap,
                       stationary_eta=round(eta,4),observed_by=round(touch["time"]-launch["time"],4),
                       hold=round(hold,4)))
assert len(checks)==10 and len(rows)==13
print(checks)
(root/"audit.json").write_text(json.dumps(checks,indent=2))
