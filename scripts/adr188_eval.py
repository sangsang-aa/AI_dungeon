"""Frozen single-row model, ADR-185 suite and preregistered held-out geometry."""
import argparse
import json
from hashlib import sha256
from pathlib import Path

import torch

from etg_gym.course_policy import RowPolicy
from scripts.adr186_compare import evaluate


def run(model,out,holdout):
    torch.set_num_threads(1)
    data = torch.load(model,weights_only=True)
    if data["policy"]!="row-v1":
        raise ValueError("wrong policy")
    net = RowPolicy().eval()
    net.load_state_dict(data["net"])
    out.mkdir(parents=True,exist_ok=False)
    report = dict(model=sha256(model.read_bytes()).hexdigest(),iteration=data["iteration"])
    for held in ([False,True] if holdout else [False]):
        name = "holdout" if held else "reference"
        stats,cases = evaluate(net,held)
        report[name] = stats
        (out/(name+".json")).write_text(json.dumps(cases,indent=2))
        print(name,stats,flush=True)
    (out/"report.json").write_text(json.dumps(report,indent=2))


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("model",type=Path)
    p.add_argument("out",type=Path)
    p.add_argument("--holdout",action="store_true")
    a = p.parse_args()
    run(a.model,a.out,a.holdout)
