"""Compare past cues with first visible enemy volleys. No simulator or policy calls."""
import argparse
from collections import Counter, defaultdict
import json
from math import atan2, degrees, hypot
from pathlib import Path
from statistics import median

from etg_gym.attack_probe import inspect_frame
from etg_gym.red_layout import attack_layouts
from scripts.adr176_action_audit import check, read, sha
from scripts.adr190_audit import audit, summary

WINDOW = 4
SIGNALS = ("prefire", "firing", "aimed")


def error(a, b):
    return None if a is None or b is None else abs((a-b+180) % 360-180)


def angle(x, y):
    return degrees(atan2(y,x)) if hypot(x,y)>1.e-6 else None


def cues(actor, player):
    gun = actor["gun"] or {}
    target = angle(player["x"]-actor["x"], player["y"]-actor["y"])
    barrel_target = (angle(player["x"]-gun["x"], player["y"]-gun["y"]) if gun else None)
    gap = error(gun.get("angle"),barrel_target)
    return dict(facing=actor["facing"], gun=gun.get("angle"), target=target,
                distance=hypot(player["x"]-actor["x"],player["y"]-actor["y"]),
                configured=gun.get("configured"), prefire=gun.get("prefire"),
                firing=gun.get("firing"), aimed=None if gap is None else gap<=15)


def timeline(frames, episode):
    """Only consecutive observations of the same instance and owner carry forward."""
    previous = {}
    ticks, events = [], []
    for i,raw in enumerate(frames):
        actors, shots = inspect_frame(raw)
        if i:
            dt = raw["time"]-frames[i-1]["time"]
            check(raw["seq"]==frames[i-1]["seq"]+1 and 0<dt<=.20001, "invalid sampling interval")
            check(actors.keys()==ticks[-1].keys(),"actor roster changed")
        else:
            check(not shots, "reset has active shots")
        tick = {uid:cues(e,raw["player"]) for uid,e in actors.items()}
        groups = defaultdict(list)
        for uid,b in shots.items():
            old = previous.get(uid)
            if old and old["source_id"]==b["source_id"]:
                # Red shotgun pellets travel straight. Detect a recycled ID after a teleport.
                residual = hypot(b["x"]-old["x"]-dt*old["vx"],b["y"]-old["y"]-dt*old["vy"])
                if residual<=.5:
                    continue
            groups[b["source_id"]].append(b)
        previous = shots
        for uid,pellets in groups.items():
            direction = angle(sum(b["vx"] for b in pellets),sum(b["vy"] for b in pellets))
            history = []
            for lag in range(1,min(WINDOW,i)+1):
                obs = ticks[-lag][uid]
                history.append(dict(lag=lag,lead=round(raw["time"]-frames[i-lag]["time"],5),
                                    **{k:obs[k] for k in (*SIGNALS,"distance")},
                                    **{k+"_error":error(obs[k],direction) for k in ("gun","facing","target")}))
            events.append(dict(episode=episode,seq=raw["seq"],index=i,actor=uid,
                               pellets=len(pellets),angle=direction,history=history))
        ticks.append(tick)
    return ticks, events


def stats(values):
    data = sorted(v for v in values if v is not None)
    if not data:
        return dict(n=0)
    return dict(n=len(data),median=round(median(data),5),p90=round(data[(9*len(data)-1)//10],5),
                max=round(data[-1],5),min=round(data[0],5))


def results(runs):
    events = [e for _,group in runs for e in group]
    samples = [s for timeline,_ in runs for tick in timeline for s in tick.values()]
    full = [e for e in events if len(e["history"])==WINDOW]
    out = dict(frames=sum(len(t) for t,_ in runs),actor_frames=len(samples),
               available={k:sum(s[k] is not None for s in samples) for k in ("gun","facing",*SIGNALS)},
               configured=sum(s["configured"] is True for s in samples),
               gun_facing_gap=stats(error(s["gun"],s["facing"]) for s in samples),
               volleys=len(events),incomplete_history=len(events)-len(full),
               pellet_counts=dict(Counter(str(e["pellets"]) for e in events)),signals={},angles={})
    for key in SIGNALS:
        warnings = hits = censored = eligible = imminent = 0
        for ticks,group in runs:
            births = {(e["index"],e["actor"]) for e in group}
            for i,tick in enumerate(ticks):
                for uid,s in tick.items():
                    if i+WINDOW>=len(ticks):
                        censored += int(s[key] is True)
                        continue
                    if s[key] is None:
                        continue
                    positive = any((i+lag,uid) in births for lag in range(1,WINDOW+1))
                    eligible += 1
                    imminent += int(positive)
                    if s[key]:
                        warnings += 1
                        hits += int(positive)
        leads = [max((h["lead"] for h in e["history"] if h[key]),default=None) for e in full]
        covered = sum(v is not None for v in leads)
        out["signals"][key] = dict(eligible=eligible,imminent=imminent,warnings=warnings,
            hits=hits,false_alarms=warnings-hits,censored_warnings=censored,
            precision=hits/warnings if warnings else None,covered=covered,missed=len(full)-covered,
            unavailable_windows=sum(all(h[key] is None for h in e["history"]) for e in full),
            recall=covered/len(full) if full else None,earliest_lead_seconds=stats(leads))
    for lag in range(WINDOW):
        past = [e["history"][lag] for e in full]
        out["angles"][str(lag+1)] = {key:stats(h[key] for h in past)
                                      for key in ("lead","gun_error","facing_error","target_error")}
    return out


def opportunities(frames, trace, events):
    """Input at seq precedes the action ACK at seq+1. A lock is not a free choice."""
    choices = {seq-1:(a,values is not None) for seq,a,_,values in trace}
    records = []
    for event in events:
        i,uid = event["index"],event["actor"]
        window = []
        for h in reversed(event["history"]):
            if not h["prefire"]:
                continue
            raw = frames[i-h["lag"]]
            gun = next(e["gun"] for e in raw["room"]["enemies"] if e["actor_id"]==uid)
            p = raw["player"]
            a,free = choices[raw["seq"]]
            window.append(dict(seq=raw["seq"],lead=h["lead"],free=free,action=a,
                               body=h["distance"],muzzle=hypot(gun["x"]-p["x"],gun["y"]-p["y"]),
                               gun_error=h["gun_error"]))
        records.append(dict(episode=event["episode"],seq=event["seq"],actor=uid,window=window,
                            hp_loss=frames[i-1]["player"]["hp"]-frames[i]["player"]["hp"],
                            next_action=choices.get(event["seq"],(None,))[0]))
    return records


def report(root):
    batch = read(root/"report.json")
    rows, runs, windows = [], [], []
    check(batch["n"]==3 and batch["layout_seed"]==19327,"expected three new layouts")
    for i,sites in enumerate(attack_layouts()):
        folder = root/f"{i:02}"
        rec = read(folder/"accepted.json")
        row = rec["row"]
        check(row==batch["rows"][i] and rec["model"]==batch["model"] and row["attack_version"]==1
              and tuple(row["sites"])==sites and row["seed"] is None,"wrong attack session")
        rows.append(audit(folder))
        path = folder/str(rec["attempt"])/"wire.jsonl"
        check(sha(path)==row["wire"],"wire changed")
        with path.open(encoding="utf8") as f:
            frames = [e["raw"] for line in f if (e:=json.loads(line))["kind"]=="recv"
                      and row["first"]<=e["raw"]["seq"]<=row["last"]-int(row["death"])]
        check(len(frames)==row["steps"]+1-int(row["death"]),"incomplete episode")
        runs.append(timeline(frames,i+1))
        trace = read(path.parent/"live.json")["trace"]
        windows.extend(opportunities(frames,trace,runs[-1][1]))
    return dict(game=summary(rows),model=batch["model"],summary=results(runs),
                episodes=[results([run]) for run in runs],events=[e for _,events in runs for e in events]), windows


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    root = p.parse_args().root/"attack"
    data, windows = report(root)
    for output,content in ((root/"aim.json",data),(root/"windows.json",windows)):
        if output.exists():
            check(read(output)==content,"audit changed: "+output.name)
        else:
            with output.open("x",encoding="utf8") as f:
                json.dump(content,f,indent=2,allow_nan=False)
    print(data["game"])
    print(data["summary"])
