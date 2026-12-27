"""Inspect action support before any updates."""
from copy import deepcopy
from pathlib import Path
import json
import torch
from etg_gym.course_policy import Policy

SOURCE = Path("artifacts/adr183_course_obs/check02/frames.jsonl")
ROOT = Path("artifacts/adr184_ppo")
SEED = 18427


def check(net):
    data = {f["seq"]:f["observation"] for f in map(json.loads,SOURCE.read_bytes().splitlines())}
    obs = data[209]
    def probs(o):
        return net.distribution(o).probs
    p = probs(obs)
    assert torch.equal(p,probs(data[325])) and p.min()>0 and abs(p.sum()-1)<1e-6
    assert probs(data[210])[1]==1
    cases = {}
    for label in ("solid","mirror","clear","gap","far"):
        o = deepcopy(obs)
        if label=="mirror":
            o["goal"][2] *= -1
        if label in ("clear","gap"):
            for shot in o["shots"]:
                if label=="clear" or abs(shot[1]*20)<1:
                    shot[:] = [0.]*6
        if label=="far":
            for shot in o["shots"]:
                if shot[0]:
                    shot[2]+=.15
        q = probs(o)
        cases[label] = dict(walk=float(q[1]),roll=float(q[9]),delta=float((q-p).abs().max()))
        assert label=="solid" or cases[label]["delta"]>0
    dist = net.distribution(obs)
    actions = dist.sample((50000,))
    err = (torch.bincount(actions,minlength=17)/len(actions)-p).abs().max()
    assert err<.01 and torch.allclose(dist.log_prob(actions),p[actions].log(),atol=1e-6)
    return dict(seed=SEED, cases=cases, max_error=float(err), normalized=float(p.sum()))


if __name__=="__main__":
    torch.manual_seed(SEED)
    torch.set_num_threads(1)
    result = check(Policy())
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT/"initial.json").open("x") as f:
        json.dump(result,f,indent=2)
    print(result)
