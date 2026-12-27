"""Frozen deterministic two-red evaluation with an exact, network-free replay."""
import argparse
import gc
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import torch

from etg_gym.course_policy import decode
from etg_gym.course_survival import Survival
from etg_gym.roll_env import make_roll_env, Wire
from scripts.adr181_wall_probe import LOG, wait_for_pause


def run(net,folder,live):
    wire = None
    path = folder/"wire.jsonl"
    if not live:
        wire = Wire(map(json.loads,path.read_bytes().splitlines()))
    env = make_roll_env(client=wire,bonus=False,horizon=60.,roster=3,shot_velocity=1,
                        walk_bounds=1,bullet_geometry=True,roll_window=1)
    rows = []
    try:
        for i in range(3):
            _,initial = env.reset()
            roll_ids,contacts,through,matched = set(),set(),set(),set()
            stop = idle = loss = 0.
            max_dt = 0.
            steps = 0
            while True:
                raw = env.last_raw
                a = net.action(raw,env.lock,env.button)
                move,roll = decode(a)
                _,reward,done,truncated,info = env.step(np.array([move,roll]))
                e = env.last_raw["events"]["roll"]
                if truncated or info["applied_bonus"] or info["survival_reward"]!=reward:
                    raise ValueError("unexpected bonus or truncation")
                steps += 1
                max_dt = max(max_dt,info["dt"])
                if roll:
                    roll_ids.add(e["id"])
                if e["crossed"]:
                    through.add(e["id"])
                if e["matched"]:
                    matched.add(e["id"])
                if e["contact"]:
                    contacts.add(e["id"])
                loss += info["damage_taken"]
                if move==0:
                    stop += info["dt"]
                    if raw["projectiles"]["count"]:
                        idle += info["dt"]
                if done:
                    break
            elapsed = info["game_time"]-initial["game_time"]
            row = dict(episode=i+1,first=initial["seq"],last=info["seq"],steps=steps,
                       seconds=round(elapsed,4),damage=loss,death=bool(info["death_delta"]),
                       survived=not info["death_delta"] and elapsed>=60-1e-8,
                       rolls=len(roll_ids),contact=len(contacts),crossed=len(through),matched=len(matched),
                       stopped=round(stop,4),stopped_with_shots=round(idle,4),max_dt=round(max_dt,4))
            rows.append(row)
            if live:
                print(row,flush=True)
                (folder/f"ep{i+1}.json").write_text(json.dumps(row,indent=2))
        _,final = env.reset()
        if not live:
            wire.finish()
        return dict(rows=rows,restored=final["seq"])
    finally:
        env.close()
        if live:
            env.base.client.save(path)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("model",type=Path)
    p.add_argument("folder",type=Path)
    p.add_argument("--live",action="store_true")
    a = p.parse_args()
    torch.set_num_threads(1)
    net = Survival().eval()
    checkpoint = torch.load(a.model,weights_only=True)
    net.load_state_dict(checkpoint["net"])
    net.requires_grad_(False)
    folder = a.folder
    if a.live:
        folder.mkdir(parents=True,exist_ok=False)
        offset = LOG.stat().st_size
        # A bounded three-episode trace holds many live objects. Avoid scanning
        # them between a receipt and its next command, then restore normal GC.
        collect = gc.isenabled()
        gc.collect()
        gc.disable()
        try:
            result = run(net,folder,True)
        finally:
            if collect:
                gc.enable()
            wait_for_pause(offset)
            (folder/"plugin.log").write_bytes(LOG.read_bytes()[offset:])
    replayed = run(net,folder,False)
    report = dict(results=replayed,iteration=checkpoint["iteration"],
                  model=sha256(a.model.read_bytes()).hexdigest(),
                  wire=sha256((folder/"wire.jsonl").read_bytes()).hexdigest())
    dst = folder/"report.json"
    if a.live:
        if result!=replayed:
            raise ValueError("live and replay differ")
        dst.write_text(json.dumps(report,indent=2))
    if json.loads(dst.read_bytes())!=report:
        raise ValueError("report mismatch")
    print("verified",replayed)


if __name__=="__main__":
    main()
