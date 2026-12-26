"""Read-only evaluation on the previous frozen states and held-out human actions."""
import argparse
import json
from pathlib import Path

import numpy as np
import torch

if __package__:
    from . import adr135_short as run
    from .adr131_behavior import human_events, feasible, reconstruct_raw
    from .adr135_timing import read
else:
    import adr135_short as run
    from adr131_behavior import human_events, feasible, reconstruct_raw
    from adr135_timing import read

from etg_gym.roll_prediction import roll_features, SCALE

p, j = run.p, run.j


def heldout():
    data = p.load(p.REPORTS/"adr110-clean-bc.json")["data"]
    games, (obs, prev, target) = p.heldout(data["sessions"][2], data["files"])
    rows = [r for g in games for r in g[:-1]]
    clock = torch.tensor([1-(r["t"]-g[0]["t"])/60 for g in games for r in g[:-1]])
    clock = clock[:, None, None].expand(-1, 9, 1)
    x = j.t.expand(torch.cat((obs, clock), -1), [len(g)-1 for g in games])
    raw = [reconstruct_raw(r) for r in rows]
    geo = torch.from_numpy(np.stack([roll_features(r) for r in raw]))
    events = [e for g in games for e in human_events(g, 0)]
    np.testing.assert_array_equal(target.numpy(), [e["action"] for e in events])
    starts = [i for i, e in enumerate(events) if e["risk"] and prev[i] == 0 and target[i] != 0]
    assert len(starts) == 31
    return torch.cat((x, geo), -1), prev, target, {i: feasible(raw[i]) for i in starts}


@torch.no_grad()
def human(policy, demo):
    x, prev, target, starts = demo
    a = policy.get_distribution(x[..., :policy.observation_space.shape[-1]]).mode()
    maintain = (prev != 0) & (prev == target)
    hold = (prev == 0) & (target == 0)
    return dict(n=len(a), exact=int(((a[:, 0] == target) & (a[:, 1] == 0)).sum()),
                maintain=int(maintain.sum()), false_stops=int((a[maintain, 0] == 0).sum()),
                holds=int(hold.sum()), false_moves=int((a[hold, 0] != 0).sum()),
                risk_starts=len(starts), feasible=sum(int(a[i, 0]) in valid for i, valid in starts.items()),
                rolls=int(a[:, 1].sum()))


@torch.no_grad()
def risk(policy, states, mask_geometry=False):
    near = states[:, 1:, 67] * float(SCALE[2]) < 2.
    x = states[..., :policy.observation_space.shape[-1]].clone()
    if mask_geometry:
        x[..., 65:] = 0
    move, button = j.probabilities(policy, x, False)
    press = (button[:, 1:, 1] if button.ndim == 3 else button[:, 1:2].expand(-1, 8))
    joint = move[:, 1:] * press
    # Within-state comparison avoids comparing only unrelated rooms or times.
    both = near.any(1) & ~near.all(1)
    def per_state(mask):
        return ((press * mask).sum(1)[both]/mask.sum(1)[both]).mean().item()
    return dict(states=len(x), mixed_states=int(both.sum()), near=per_state(near),
                far=per_state(~near), joint_near=joint[near].sum().item()/len(x),
                roll_per_step=joint.sum(1).mean().item(), max_press=press.max().item(),
                top_rolls=int(policy.get_distribution(x).mode()[:, 1].sum()))


def report(root, fixed):
    torch.set_num_threads(1)
    config = p.load(root/"setup.json")
    assert config["schedule"] == list(map(list, run.plan()))
    states = torch.tensor([r["obs"] for _, rows in read(fixed) for r in rows[:-1]
                           if not r["raw"]["player"]["rolling"]], dtype=torch.float32)
    assert states.shape[1:] == (9, 68)
    demo = heldout()
    games = {arm: {} for arm in run.ARMS}
    for arm, name, seed, train, det in run.plan():
        g = p.load(root/arm/(name+".json"))
        assert (seed, train, det) == (g["seed"], g["training"], g["deterministic"])
        assert g["bonus_enabled"] == train and ("update" in g) == train
        path = root/arm/((name if train else f"train{run.TRAIN:02d}")+".zip")
        assert p.sha(path) == g["sha256"]
        games[arm][name] = g
    totals = run.totals(games)
    assert totals == p.load(root/"progress.json")
    out = dict(totals=totals, diagnostics={})
    for arm in run.ARMS:
        model, bc, setup = j.initialize(directed=True, landing=arm == "obs68")
        try:
            assert config["models"][arm] == setup
            result = dict(initial_human=human(model.policy, demo), initial_risk=risk(model.policy, states))
        finally:
            model.env.close()
        last = p.PPO.load(root/arm/f"train{run.TRAIN:02d}.zip", device="cpu")
        result.update(human=human(last.policy, demo), risk=risk(last.policy, states),
                      flags={n: g["flags"] for n, g in games[arm].items() if g["flags"]},
                      rejected={n: g["rejected"] for n, g in games[arm].items() if g["rejected"]},
                      max_joint_error=max(g["joint_error"] for g in games[arm].values()),
                      max_gae_error=max(g["gae_error"] for g in games[arm].values()))
        if arm == "obs68":
            result["masked"] = risk(last.policy, states, True)
        out["diagnostics"][arm] = result
    return out


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("fixed", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = report(args.root, args.fixed)
    if args.out:
        run.j.prior.write(args.out, result)
    print(json.dumps(result, indent=2, allow_nan=False))
