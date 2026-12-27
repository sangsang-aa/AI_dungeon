"""Frozen mixed-enemy generalization. Offline unless --live is supplied."""
import argparse
import gc
import json
from pathlib import Path
import traceback

import numpy as np
import torch

from etg_gym.attack_obs import AttackPPO
from etg_gym.course_survival import Survival
from etg_gym.mixed_eval import Exposure, arena, plan, validate, NAMES
from etg_gym.red_trap import TimedRows
from scripts.adr190_red import (CONFIG,DLL,LOG,check,decide,decode,episode,network,
                                predict,read,save,segments,sha,wait_for_pause)
from scripts.adr190_audit import audit,summary
from scripts.adr196_ppo import confirm

ARCHIVE = Path("artifacts/frozen/adr196-update32")
MODEL = ARCHIVE/"update32.pt"
DIGEST = "323c30111f2155ae2cc7a1d61591fb7622fca9109206316cc7ebea1f4dc9280e"
PLUGIN = "b0bcace15d508c16ec8ab4e717a335b69fa409d3c78e29520c3b2619313ce04f"


def frozen():
    check(sha(MODEL)==DIGEST==read(ARCHIVE/"audit32.json")["model"],"wrong frozen candidate")
    net = AttackPPO(Survival())
    net.load_state_dict(torch.load(MODEL,weights_only=True)["net"],strict=True)
    return net.requires_grad_(False).eval()


@torch.no_grad()
def run(net,sites,sides,folder,live):
    path = folder/"wire.jsonl"
    env = arena(sites,sides,None if live else path)
    trace,pressure = [],[]
    flags = {k:set() for k in ("contact","crossed","matched")}
    rolls = effective = decisions = 0
    stop = damage = dt = 0.
    try:
        _,initial = env.reset()
        raw = env.last_raw
        offsets = validate(raw,sites)
        counts = Exposure(raw)
        timed = TimedRows(raw,sides)
        while True:
            raw = env.last_raw
            p = raw["player"]
            a,choice = decide(net,raw,3,env.lock,env.button,None)
            decisions += int(choice is not None)
            if not live and not (env.lock or env.button or p["rolling"] or p["invuln"] or p["dodge_cd"]>0):
                pred = predict(raw)
                if pred["group"]!="A":
                    pressure.append(dict(ep=1,step=len(trace),group=pred["group"],a=a,seq=raw["seq"],
                                         safe_roll=a>=9 and not pred["unsafe"][a-9]))
            move,roll = decode(a)
            _,r,done,trunc,info = env.step(np.array([move,roll]))
            check(not trunc and not info["applied_bonus"] and info["survival_reward"]==r,"reward")
            if not info["death_delta"]:
                counts.observe(env.last_raw)
                timed.observe(env.last_raw)
            damage += info["damage_taken"]
            stop += info["dt"] if move==0 else 0.
            dt = max(dt,info["dt"])
            rolls += int(info["roll_started"])
            effective += int(info["effective_dodge"])
            e = env.last_raw["events"]["roll"]
            for key,ids in flags.items():
                if e[key]:
                    ids.add(e["id"])
            trace.append([info["seq"],a,r,None if choice is None else [choice["v"],choice["logp"]]])
            if done:
                break
        elapsed = info["game_time"]-initial["game_time"]
        death = bool(info["death_delta"])
        timed.finish()
        check(death or (elapsed>=60-1e-8 and timed.slot==6),"incomplete timed episode")
        check(abs(sum(t[2] for t in trace)-(.1*min(elapsed,60)-damage-3*death))<1.e-6,"return")
        if not live:
            env.base.client.finish()
        row = dict(sites=list(sites),sides=sides,offsets=offsets,first=initial["seq"],last=info["seq"],
                   steps=len(trace),decisions=decisions,death=death,seconds=round(elapsed,4),
                   rolls=rolls,effective=effective,stop=round(stop,4),damage=damage,max_dt=round(dt,4),
                   waves=timed.waves,skipped=timed.skips,exposure=counts.counts,
                   **{k:len(v) for k,v in flags.items()})
        return dict(row=row,trace=trace),pressure
    finally:
        env.close()
        if live:
            env.base.client.save(path)


def capture(net,sites,sides,folder):
    offset = LOG.stat().st_size
    enabled = gc.isenabled()
    gc.collect()
    gc.disable()
    try:
        results,_ = run(net,sites,sides,folder,True)
        save(folder/"live.json",results)
    finally:
        if enabled:
            gc.enable()
        wait_for_pause(offset)
        with LOG.open("rb") as f:
            f.seek(offset)
            (folder/"plugin.log").write_bytes(f.read())


def trial(net,home,sites,sides,live):
    accepted = home/"accepted.json"
    if accepted.exists():
        attempt = read(accepted)["attempt"]
    else:
        check(live,"missing mixed trial")
        attempt = 0
        while (home/str(attempt)).exists():
            attempt += 1
        folder = home/str(attempt)
        folder.mkdir(parents=True)
        try:
            capture(net,sites,sides,folder)
        except Exception:
            (folder/"failure.txt").write_text(traceback.format_exc(),encoding="utf8")
            raise
    folder = home/str(attempt)
    result,pressure = run(net,sites,sides,folder,False)
    check(result==read(folder/"live.json"),"mixed replay mismatch")
    row = result["row"]
    runs = segments(pressure,None)
    c = [next(p for p in group if p["group"]=="C") for group in runs if any(p["group"]=="C" for p in group)]
    row.update(danger=len(runs),only_roll=len(c),selected=sum(p["a"]>=9 for p in c),
               safe=sum(p["safe_roll"] for p in c),wire=sha(folder/"wire.jsonl"))
    confirm(folder/"pressure.json",pressure,live)
    confirm(accepted,dict(attempt=attempt,model=DIGEST,dll=PLUGIN,row=row),live)
    verified = audit(home)
    print(home,"seconds",row["seconds"],"damage",row["damage"],"rolls",row["rolls"],
          "visible groups",{k:v["groups"] for k,v in row["exposure"].items()},flush=True)
    return verified


def execute(root,live):
    torch.set_num_threads(1)
    net = frozen()
    cfg = read(ARCHIVE/"setup.json")["cfg"]
    if live:
        check(sha(DLL)==PLUGIN and sha(CONFIG)==cfg,"unexpected deployment")
    config = dict(model=DIGEST,dll=PLUGIN,cfg=cfg,roster=NAMES,
                  plan=[dict(sites=list(s),sides=t) for s,t in plan()])
    confirm(root/"setup.json",config,live)
    rows = [trial(net,root/"mixed"/f"{i:02}",s,t,live) for i,(s,t) in enumerate(plan())]
    # Reuse the standard stationary reset and original double-red verification.
    episode(net.base,MODEL,(),root/"restore",live=live,probe=True)
    check(sha(MODEL)==DIGEST,"archive changed")
    metrics = summary(rows)
    metrics["enemy_groups"] = {name:[r["exposure"][name]["groups"] for r in rows] for name in NAMES.values()}
    metrics["exposure_ok"] = (all(min(v)>0 for v in metrics["enemy_groups"].values())
                              and all(s["fired"]>0 for s in metrics["by_source"].values()))
    metrics["passed"] = metrics["exposure_ok"] and metrics["death"]==0
    prior = read(ARCHIVE/"audit32.json")["eval"]["sides"]["after"]
    confirm(root/"report.json",dict(summary=metrics,prior=prior,rows=rows),live)
    print(metrics,flush=True)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root",type=Path)
    parser.add_argument("--live",action="store_true")
    args = parser.parse_args()
    execute(args.root,args.live)
