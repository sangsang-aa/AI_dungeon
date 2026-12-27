"""Paired frozen ADR-185 diagnostics, including nonterminal waiting."""
import argparse
import json
from pathlib import Path
from itertools import product

import torch

from etg_gym.course_policy import Policy
from scripts.adr185_transfer import trial, summary, SPEEDS, DIST, LEADS


def evaluate(net, held=False):
    distances, leads, speeds = ((4.25,5.25,6.5),(4.5,6.25),(3.5,5.5,7.5)) if held else (DIST,LEADS,SPEEDS)
    cases = []
    for d, distance in product(range(1,9),distances):
        cases.append(trial(net,d,distance,"empty",0.,0.))
        for kind, lead, speed in product(("solid","gap"),leads,speeds):
            r = trial(net,d,distance,kind,lead,speed)
            if kind=="gap":
                r["walkable"] = trial(None,d,distance,kind,lead,speed)["end"]=="arrived_clean"
            cases.append(r)
    report = {}
    for k in ("solid","gap","empty","walkable"):
        group = [r for r in cases if r.get("walkable") ] if k=="walkable" else [r for r in cases if r["kind"]==k]
        stats = summary(group)
        stats["wait_before_roll"] = sum(0 in r["actions"][:next(i for i,a in enumerate(r["actions"]) if a>8)]
                                        for r in group if r["rolls"])
        report[k] = stats
    return report,cases


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out",type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True,exist_ok=False)
    torch.set_num_threads(1)
    report = {}
    for name,root,steps in (("old","adr184_ppo/train02",("best","latest")),
                            ("fixed","adr186_cost/train01",("iter080","iter120"))):
        for it,step in zip((80,120),steps):
            checkpoint = torch.load(Path("artifacts")/root/(step+".pt"),weights_only=True)
            assert checkpoint["iteration"]==it and checkpoint["seed"]==18427
            net = Policy().eval()
            net.load_state_dict(checkpoint["net"])
            stats,cases = evaluate(net)
            key = name+str(it)
            print(key,stats["solid"],stats["walkable"]["rolled"],stats["empty"]["rolled"],flush=True)
            report[key] = stats
            (args.out/(key+".json")).write_text(json.dumps(cases,indent=2))
    (args.out/"report.json").write_text(json.dumps(report,indent=2))
