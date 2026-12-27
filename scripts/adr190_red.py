"""ADR-190. One TCP connection per trial. Replay without a network by default."""
import argparse
from collections import Counter
import gc
import json
from pathlib import Path
import traceback
import time

import numpy as np
import torch
from torch.distributions import Categorical
from etg_gym.red_layout import arena, schedule, validate, attack_layouts
from etg_gym.attack_probe import inspect_frame, strip_probe
from etg_gym.attack_obs import AttackPPO
from etg_gym.red_trap import TimedRows, side_plan
from etg_gym.course_policy import decode
from etg_gym.course_survival import Survival, project
from scripts.adr176_action_audit import RED, check, read, sha, predict, segments
from scripts.adr181_wall_probe import LOG, wait_for_pause

BASE = Path("artifacts/adr189_survival/train02/best.pt")
DLL = LOG.parent/"plugins/EtgGym/EtgGym.dll"
CONFIG = LOG.parent/"config/com.etggym.demo.cfg"
PROBES = [(1,2,3),(4,5,6),(7,8,9),(10,11,12),(5,10),(1,2,3),()]


def save(file,data):
    with file.open("x",encoding="utf8") as f:
        json.dump(data,f,indent=2,allow_nan=False)


def network(model):
    net = Survival().eval()
    net.load_state_dict(torch.load(model,weights_only=True)["net"])
    return net


@torch.no_grad()
def decide(net,raw,n,lock,button,rng):
    if lock:
        return lock,None
    ctx,geo = project(raw,red_count=n)
    x = net.pack(raw,ctx,geo) if isinstance(net,AttackPPO) else net.embed(ctx[None],geo[None])
    logits,value = net(x)
    if button:
        logits[:,9:] = -torch.inf
    dist = Categorical(logits=logits)
    a = (torch.multinomial(dist.probs[0],1,generator=rng).item() if rng is not None
         else int(logits[0].argmax()))
    return a,dict(x=x[0],a=a,logp=float(dist.logits[0,a]),v=float(value[0]),
                  button=bool(button),reward=0.)


def run(net,sites,folder,seed,live,probe=False,trap=False,attack=False):
    path = folder/"wire.jsonl"
    learned = isinstance(net,AttackPPO)
    if learned and (not attack or probe or len(sites)!=3 or (trap and not isinstance(trap,str))):
        raise ValueError("missing attack input for policy")
    if attack and not learned and (seed is not None or probe or trap or len(sites)!=3):
        raise ValueError("attack probe is for frozen triples only")
    env = arena(sites,None if live else path,trap,attack)
    rng = torch.Generator().manual_seed(seed) if seed is not None else None
    trace,choices,pressure = [],[],[]
    flags = {k:set() for k in ("contact","crossed","matched")}
    stop = damage = dt = 0.
    rolls = effective = 0
    try:
        _,initial = env.reset()
        layout = validate(env.last_raw,sites or (1,2))
        timed = TimedRows(env.last_raw,trap) if trap else None
        check(trap or "course" not in env.last_raw,"unexpected trap")
        row = dict(sites=list(sites),offsets=[list(o) for o in layout],first=initial["seq"],seed=seed)
        inspect_frame(env.last_raw,attack,timed=bool(trap))
        if learned:
            row["policy_version"] = net.policy_version
        if attack:
            row["attack_version"] = 1
        if not probe:
            while True:
                raw = env.last_raw
                p = raw["player"]
                check([e["guid"] for e in raw["room"]["enemies"]]==[RED]*len(sites),"roster changed")
                a,choice = decide(net,raw,len(sites),env.lock,env.button,rng)
                if attack and not learned and not live and choice is not None:
                    clean = strip_probe(raw)
                    old,baseline = decide(net,clean,3,0,env.button,None)
                    check(old==a and torch.equal(choice["x"],baseline["x"]),"attack data changed decision")
                if choice is not None:
                    choice["base"] = .1*max(0.,60.-(raw["time"]-initial["game_time"]))
                    choice["v"] += choice["base"]
                    choices.append(choice)
                move,roll = decode(a)
                if not live and not (env.lock or env.button or p["rolling"] or p["invuln"] or p["dodge_cd"]>0):
                    pred = predict(raw)
                    if pred["group"]!="A":
                        pressure.append(dict(ep=1,step=len(trace),group=pred["group"],a=a,
                                             paths=pred["walk"]+pred["escape"],seq=raw["seq"],
                                             safe_roll=a>=9 and not pred["unsafe"][a-9]))
                _,r,done,trunc,info = env.step(np.array([move,roll]))
                if not info["death_delta"]:
                    inspect_frame(env.last_raw,attack,timed=bool(trap))
                if timed and not info["death_delta"]:
                    timed.observe(env.last_raw)
                check(not trunc and not info["applied_bonus"] and info["survival_reward"]==r,"reward")
                choices[-1]["reward"] += r
                dt = max(dt,info["dt"])
                damage += info["damage_taken"]
                if move==0:
                    stop += info["dt"]
                rolls += int(info["roll_started"])
                effective += int(info["effective_dodge"])
                e = env.last_raw["events"]["roll"]
                for k,ids in flags.items():
                    if e[k]:
                        ids.add(e["id"])
                trace.append((info["seq"],a,r,None if choice is None else (choice["v"],choice["logp"])))
                if done:
                    break
            seconds = info["game_time"]-initial["game_time"]
            death = bool(info["death_delta"])
            check(death or seconds>=60-1e-8,"short live episode")
            if timed:
                timed.finish()
                check(death or timed.slot==6,"missing timed rows")
                row.update(waves=timed.waves,skipped=timed.skips)
                if timed.plan:
                    row["sides"] = timed.plan
            check(abs(sum(o["reward"] for o in choices)-(.1*min(seconds,60)-damage-3*death))<1e-6,"return")
            row.update(last=info["seq"],steps=len(trace),decisions=len(choices),seconds=round(seconds,4),
                       death=death,damage=damage,rolls=rolls,effective=effective,
                       stop=round(stop,4),max_dt=round(dt,4),**{k:len(v) for k,v in flags.items()})
        if not live:
            env.base.client.finish()
        return row,trace,choices,pressure
    finally:
        env.close()
        if live:
            env.base.client.save(path)


def record(net,sites,folder,seed,probe,trap,attack=False):
    offset = LOG.stat().st_size
    enabled = gc.isenabled()
    gc.collect()
    gc.disable()
    try:
        row,trace,choices,_ = run(net,sites,folder,seed,True,probe,trap,attack)
        save(folder/"live.json",dict(row=row,trace=trace))
        if seed is not None:
            torch.save(choices,folder/"choices.pt")
    finally:
        if enabled:
            gc.enable()
        wait_for_pause(offset)
        with LOG.open("rb") as f:
            f.seek(offset)
            (folder/"plugin.log").write_bytes(f.read())


def verify(net,sites,folder,seed,probe,trap,attack=False):
    row,trace,choices,pressure = run(net,sites,folder,seed,False,probe,trap,attack)
    if trap and row["waves"] and row["waves"][-1]["fire"]:
        last = row["waves"][-1]
        cleanups = [json.loads(line.split("[wall] cleanup ")[1]) for line in
                    (folder/"plugin.log").read_text(encoding="utf8",errors="replace").splitlines()
                    if "[wall] cleanup " in line]
        check(any(c["ids"]==last["ids"] and c["fire"]==last["fire"] and not c["remaining"]
                  for c in cleanups),"final cleanup missing")
    check(read(folder/"live.json")==json.loads(json.dumps(dict(row=row,trace=trace))),"replay mismatch")
    if seed is not None:
        old = torch.load(folder/"choices.pt",weights_only=True)
        check(len(old)==len(choices),"decision count changed")
        for a,b in zip(old,choices):
            check(torch.equal(a.pop("x"),b["x"]) and all(a[k]==b[k] for k in a),"feature mismatch")
    runs = segments(pressure,None)
    c = [next(p for p in run if p["group"]=="C") for run in runs if any(p["group"]=="C" for p in run)]
    row.update(danger=len(runs),classes=dict(Counter(p["group"] for p in pressure)),
               only_roll=len(c),selected=sum(p["a"]>=9 for p in c),safe=sum(p["safe_roll"] for p in c),
               min_walk=min((p["paths"] for p in pressure),default=None),
               wire=sha(folder/"wire.jsonl"))
    return row,choices,pressure


def episode(net,model,sites,root,seed=None,live=False,probe=False,trap=False,attack=False):
    accepted = root/"accepted.json"
    if accepted.exists():
        entry = read(accepted)
        check(entry["row"].get("policy_version")==getattr(net,"policy_version",None),"wrong policy")
        check(entry["row"].get("attack_version")== (1 if attack else None),"wrong attack mode")
        check(("waves" in entry["row"])==bool(trap) and
              entry["row"].get("sides")== (trap if isinstance(trap,str) else None),"wrong trap mode")
        folder = root/str(entry["attempt"])
        check(sha(model)==entry["model"] and entry["row"]["sites"]==list(sites)
              and entry["row"]["seed"]==seed and entry["row"]["wire"]==sha(folder/"wire.jsonl"),"resume mismatch")
        if live:
            check(sha(DLL)==entry["dll"] and sha(CONFIG)==entry["cfg"],"changed plugin or config")
            if seed is None:
                return entry["row"],[]
    else:
        check(live,"missing accepted trial")
        root.mkdir(parents=True,exist_ok=True)
        attempt = 0
        while (root/str(attempt)).exists():
            attempt += 1
        folder = root/str(attempt)
        folder.mkdir()
        try:
            record(net,sites,folder,seed,probe,trap,attack)
        except Exception:
            (folder/"failure.txt").write_text(traceback.format_exc(),encoding="utf8")
            raise
    row,choices,pressure = verify(net,sites,folder,seed,probe,trap,attack)
    if accepted.exists():
        check(row==entry["row"] and pressure==read(folder/"pressure.json"),"audit mismatch")
    else:
        save(folder/"pressure.json",pressure)
        save(accepted,dict(row=row,attempt=attempt,model=sha(model),dll=sha(DLL),cfg=sha(CONFIG)))
        print(root,{k:v for k,v in row.items() if k not in ("waves","wire","offsets")},flush=True)
    return row,choices


def main():
    p = argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    p.add_argument("mode",choices=("probe","baseline","triples","pair","before","after","restore","trap","sides","attack"))
    p.add_argument("--live",action="store_true")
    p.add_argument("--model",type=Path,default=BASE)
    a = p.parse_args()
    torch.set_num_threads(1)
    net = network(a.model)
    plan = schedule()
    plan["attack"] = attack_layouts()
    plan["trap"] = plan["sides"] = plan["after"]
    keys = {"baseline":["pair","fixed","random"],"triples":["fixed","random"]}.get(a.mode,[a.mode])
    groups = ({"probe":PROBES} if a.mode=="probe" else {"restore":[()]} if a.mode=="restore" else
              {k:plan[k] for k in keys})
    for key,layouts in groups.items():
        rows = []
        for i,sites in enumerate(layouts):
            r,_ = episode(net,a.model,sites,a.root/key/f"{i:02}",live=a.live,
                          probe=key in ("probe","restore"),trap=side_plan()[i] if key=="sides" else key=="trap",
                          attack=key=="attack")
            rows.append(r)
        totals = {k:round(sum(r[k] for r in rows),4) for k in
                  ("seconds","death","damage","rolls","effective","stop","contact","crossed",
                   "matched","danger","only_roll","selected","safe") if k in rows[0]}
        report = dict(n=len(rows),totals=totals,rows=rows,layout_seed=19327 if key=="attack" else 19027,model=sha(a.model))
        path = a.root/key/"report.json"
        if path.exists():
            check(report==read(path),"report changed")
        else:
            save(path,report)
        print(key,len(rows),totals,flush=True)


if __name__=="__main__":
    main()
