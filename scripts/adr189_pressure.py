"""Post-hoc check of three clean, roll-free runs. No connection or policy input."""
import argparse
from collections import Counter
from itertools import combinations
import json
from pathlib import Path

import numpy as np

from scripts.adr176_action_audit import RED, ROOT, check, gaps, predict, read, segments, sha, trajectories


def load(root):
    report = read(root/"report.json")
    check(sha(root/"wire.jsonl")==report["wire"], "recording changed")
    raw, requests = {}, {}
    with (root/"wire.jsonl").open(encoding="utf8") as f:
        for line in f:
            e = json.loads(line)
            if e["kind"]=="recv":
                r = e["raw"]
                raw[r["seq"]] = r
            elif e["kind"]=="send":
                a = e["request"]
                requests[a["seq"]] = a
    final = raw[report["results"]["restored"]]
    check(final["reset_ok"] and final["player"]["hp"]==3 and
          [o["guid"] for o in final["room"]["enemies"]]==[RED,RED], "bad restore")
    for row in report["results"]["rows"]:
        rr = [raw[i] for i in range(row["first"],row["last"]+1)]
        check(row==read(root/f"ep{row['episode']}.json"),"episode log mismatch")
        check(len(rr)==row["steps"]+1 and rr[-1]["time"]-rr[0]["time"]>=60, "duration")
        pos, moves, times = [], [], []
        for r in rr:
            p,room = r["player"],r["room"]
            check(p["hp"]==3 and not (p["rolling"] or p["invuln"] or p["dodge_cd"])
                  and r["events"]["death_count"]==rr[0]["events"]["death_count"]
                  and r["events"]["roll"]["id"]==rr[0]["events"]["roll"]["id"]
                  and [o["guid"] for o in room["enemies"]]==[RED,RED], "requires clean unrolled runs")
            pos.append((p["x"]-room["base_x"],p["y"]-room["base_y"]))
            times.append(r["time"]-rr[0]["time"])
        for r in rr[1:]:
            a = requests[r["last_action_seq"]]
            check(not a["roll"] and not a["reset"],"unexpected action")
            moves.append(a["move"])
        dt = np.diff(times)
        check(np.all((dt>0)&(dt<=.2)) and
              abs(dt[np.array(moves)==0].sum()-row["stopped"])<.0001, "time mismatch")
        yield np.array(times[:-1]),np.array(pos[:-1]),np.array(moves),rr[:-1]


def align(t,query):
    return np.maximum(0,np.searchsorted(t,query,side="right")-1)


def audit(episodes):
    rows, pairs, frames = [], [], []
    grid = np.arange(1.,60.,.1)
    for i,j in combinations(range(len(episodes)),2):
        x,y = [pos[align(t,grid)] for t,pos,_,_ in [episodes[i],episodes[j]]]
        sep = np.linalg.norm(x-y,axis=1)
        pairs.append(dict(pair=[i+1,j+1],median=round(float(np.median(sep)),3),
                          within_one=round(float((sep<=1).mean()),4)))
    for i,(t,pos,moves,rr) in enumerate(episodes):
        other = np.array([a[align(u,t)] for j,(u,_,a,_) in enumerate(episodes) if i!=j])
        dangerous = []
        for k,r in enumerate(rr):
            p = predict(r)
            f = dict(ep=i+1,step=k,group=p["group"],time=round(float(t[k]),3),
                     move=int(moves[k]),seq=r["seq"],shots=r["projectiles"]["count"])
            frames.append(f)
            if p["group"]=="A":
                continue
            paths = trajectories(pos[k])[:81]
            safe = np.minimum(gaps(paths,p["bullets"]),gaps(paths,p["enemies"])).min(1).reshape(9,9)>0
            check(not safe[0,0] and safe.sum()==p["walk"]+p["escape"],"ADR-176 mismatch")
            direct = safe.diagonal()
            f.update(directions=int(direct[1:].sum()),options=int(safe[1:].any(1).sum()),
                     actual_held=bool(direct[moves[k]]),other_held=int(direct[other[:,k]].sum()),
                     started_safe=bool(safe[moves[k]].any()))
            dangerous.append(f)
        runs = segments(dangerous,None)
        rows.append(dict(episode=i+1,steps=len(t),classes=dict(Counter(f["group"] for f in frames if f["ep"]==i+1)),
                         runs=len(runs),roll_only_runs=sum(any(f["group"]=="C" for f in run) for run in runs),
                         danger=len(dangerous),walks=dict(Counter(f["directions"] for f in dangerous)),
                         options=dict(Counter(f["options"] for f in dangerous)),
                         actual_safe=sum(f["actual_held"] for f in dangerous),
                         other_safe=sum(f["other_held"] for f in dangerous),
                         continuation=sum(f["started_safe"] for f in dangerous),
                         stopped=sum(f["move"]==0 for f in dangerous),
                         peak_bullets=max(r["projectiles"]["count"] for r in rr),
                         bounds=[pos.min(0).tolist(),pos.max(0).tolist()]))
    return dict(rows=rows,pairs=pairs),frames


def old_cases(root,model):
    import torch
    from etg_gym.course_survival import Survival
    check(sha(model)==read(root/"report.json")["model"], "wrong model")
    net = Survival().eval()
    net.load_state_dict(torch.load(model,weights_only=True)["net"])
    cases = Path("artifacts/adr176_action_audit/audit03")
    manifest = read(ROOT/"final.json")
    ref = read(cases/"report.json")
    check(sha(ROOT/"final.json")==ref["source"], "manifest mismatch")
    runs = segments([f for f in read(cases/"frames.json") if f["group"]!="A"],None)
    data = []
    for run in runs:
        group = [f for f in run if f["group"]=="C"]
        if not group:
            continue
        key = run[0]["ep"]
        file = ROOT/key/str(manifest[key]["attempt"])/"episode.jsonl"
        check(sha(file)==ref["episodes"][key]["sha256"], "episode changed")
        lines = file.read_bytes().splitlines()
        choices = []
        for f in group:
            r = json.loads(lines[f["step"]-1])["raw"]
            pred = predict(r)
            check(pred["group"]=="C","case no longer C")
            a = net.action(r,0,0)
            choices.append(dict(step=f["step"],action=a,roll=a>=9,
                                safe_roll=a>=9 and not pred["unsafe"][a-9]))
        data.append(dict(ep=key,mode=group[0]["mode"],choices=choices))
    check(len(data)==ref["modes"]["all"]["group"]["with_c"]==9, "missing cases")
    return data


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    p.add_argument("--model",type=Path)
    args = p.parse_args()
    summary,frames = audit(list(load(args.root)))
    print(summary)
    outputs = dict(pressure=summary,pressure_frames=frames)
    if args.model:
        outputs["pressure_old"] = old_cases(args.root,args.model)
        print(outputs["pressure_old"])
    for name,data in outputs.items():
        path = args.root/(name+".json")
        if path.exists():
            check(read(path)==json.loads(json.dumps(data)), "prior result differs")
        else:
            path.write_text(json.dumps(data,indent=2),encoding="utf8")
