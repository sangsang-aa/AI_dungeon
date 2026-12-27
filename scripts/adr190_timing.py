"""Link predicted walk dead ends to actual roll receipts. Never used by the agent."""
import argparse
import json
import math
from pathlib import Path

from scripts.adr176_action_audit import check, read, segments, predict, trajectories, gaps
from scripts.adr190_wall_check import SAFE_SEGMENT
from scripts.adr190_audit import audit
from etg_gym.red_layout import schedule


def trap_context(raw, event, rolls, contacts):
    """Remove only observed trap shots at the decision, leaving the trajectory intact."""
    check(predict(raw)["group"]=="C","wrong pressure frame")
    shots = raw["projectiles"]
    normal = [p for p in shots["items"] if "course_id" not in p]
    stripped = dict(raw,projectiles=dict(shots,count=len(normal),items=normal))
    stripped.pop("course")
    group = predict(stripped)["group"]
    slot = raw["course"]["slot"]
    roll = rolls.index(event)+1 if event else None
    crossed = [e for e in contacts if e["kind"]=="crossings" and e["slot"]==slot
               and e["roll"]==roll and roll is not None]
    return dict(slot=slot,visible=len(shots["items"])-len(normal),without_row=group,
                walk_restored=group in ("A","B"),crossed=bool(crossed),
                clean=any(e["clean"] for e in crossed))


def windows(raw):
    # Require a predicted overlap inside the narrower protected interval,
    # none outside it and no predicted enemy contact along the entire roll.
    p,room=raw["player"],raw["room"]
    pred=predict(raw)
    paths=trajectories([p["x"]-room["base_x"],p["y"]-room["base_y"]])[81:]
    near=gaps(paths,pred["bullets"])<=0
    return [i+1 for i,row in enumerate(near) if row[SAFE_SEGMENT].any()
            and not row[~SAFE_SEGMENT].any() and not pred["collision"][i]]


def timing(root):
    receipt=read(root/"accepted.json")
    folder=root/str(receipt["attempt"])
    if not receipt["row"]["only_roll"]:
        return []
    r=audit(root)
    with (folder/"wire.jsonl").open(encoding="utf8") as f:
        obs={e["raw"]["seq"]:e["raw"] for line in f if (e:=json.loads(line))["kind"]=="recv"}
    trace=read(folder/"live.json")["trace"]
    events={e["seq"]:e for e in r["events"]}
    losses={h["seq"]:h["amount"] for h in r["losses"]}
    results=[]
    for run in segments(read(folder/"pressure.json"),None):
        i=next((j for j,o in enumerate(run) if o["group"]=="C"),None)
        if i is None:
            continue
        c=run[i]
        seq=c["seq"]
        ev=events.get(seq+1)
        check((ev is not None)==(c["a"]>=9) and (not ev or ev["dir"]==c["a"]-8),"roll mismatch")
        prior=[]
        for j in range(max(0,c["step"]-4),c["step"]):
            ack,action,_,decision=trace[j]
            raw=obs[ack-1]
            pl=raw["player"]
            eligible=decision is not None and not (pl["rolling"] or pl["invuln"] or pl["dodge_cd"]>0)
            prior.append(dict(seq=ack-1,lead=round(obs[seq]["time"]-raw["time"],4),eligible=eligible,
                              dirs=windows(raw) if eligible else [],action=action,
                              shots=len(raw["projectiles"]["items"]),group=predict(raw)["group"]))
        near=[]
        for k in (seq-1,seq,seq+1):
            if k not in obs:
                continue
            r0=obs[k]
            p=r0["player"]
            def dist(o):
                return round(math.hypot(o["x"]-p["x"],o["y"]-p["y"]),4)
            near.append(dict(seq=k,time=r0["time"],hp=p["hp"],
                             enemy=min(map(dist,r0["room"]["enemies"]),default=None),
                             shots=sorted(map(dist,r0["projectiles"]["items"]))[:5]))
        results.append(dict(episode=root.name,seq=seq,step=c["step"],chosen=c["a"],safe=c["safe_roll"],near=near,
                            receipt=ev,damage=losses.get(seq+1,0),prior=prior,dirs=windows(obs[seq])))
        if "trap_events" in r:
            results[-1]["trap"] = trap_context(obs[seq],ev,r["events"],r["trap_events"])
    check(len(results)==r["only_roll"],"first C count")
    return results


def summarize(rows):
    ev=[o["receipt"] for o in rows if o["receipt"]]
    return dict(first_c=len(rows),selected=len(ev),same_tick_hit=sum(o["damage"]>0 for o in rows),
                roll_same_tick_hit=sum(bool(o["receipt"]) and o["damage"]>0 for o in rows),
                clean_cross=sum(e["clean_cross"] for e in ev),
                earlier_window=sum(any(w["dirs"] for w in o["prior"]) for o in rows),
                window_now=sum(bool(o["dirs"]) for o in rows))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    p.add_argument("groups",nargs="*",default=list(schedule()))
    a=p.parse_args()
    for group in a.groups:
        n=len(schedule()["after" if group in ("trap","sides") else group])
        rows=[o for i in range(n) for o in timing(a.root/group/f"{i:02}")]
        result=dict(summary=summarize(rows),events=rows)
        if group in ("trap","sides"):
            subset=[o for o in rows if o["trap"]["walk_restored"]]
            result["summary"].update(walk_restored=len(subset),
                                     restored_rolls=sum(bool(o["receipt"]) for o in subset),
                                     restored_cross=sum(o["trap"]["crossed"] for o in subset),
                                     restored_clean=sum(o["trap"]["clean"] for o in subset))
        path=a.root/group/"timing.json"
        if path.exists():
            check(read(path)==result,"timing changed")
        else:
            with path.open("x") as f:
                json.dump(result,f,indent=2)
        print(group,result["summary"])
