"""Read-only attribution of the pre-update timing gradient on accepted live episodes."""
import argparse
from pathlib import Path

import torch

from scripts.adr171_split import ARMS, GATE_SCALE, Pilot, check_file, rp, require, schedule


def batch_weights(adv, size, seed):
    """Sum per-batch means using the actual epoch permutations, holding theta fixed."""
    rng = torch.Generator().manual_seed(seed+1000)
    weights = torch.zeros_like(adv, dtype=torch.double)
    for _ in range(rp.PARAMS["n_epochs"]):
        for ids in torch.randperm(len(adv), generator=rng).split(size):
            a = adv[ids]
            weights[ids] += ((a-a.mean())/(a.std()+1e-8)).double()/len(ids)
    return weights


def attribute(loop, rows, seed, batch_size):
    steps = rows[1:]
    rew, payments = rp.training_rewards(rows, loop.cfg, train=True, bonus=True,
                                        trace=["native"]*len(steps))
    locks = [s["lock"] for s in steps]
    buf, _ = rp.build_buffer(loop.model, rows, locks, rewards=rew)
    x = torch.from_numpy(buf.observations[:, 0])
    actions = torch.from_numpy(buf.actions[:, 0]).long()
    b = loop.base(x, locks, True)
    head = loop.learner.head
    d = loop.trial.distribution(head, x, b, training=True)
    old = torch.tensor([s["logp"] for s in steps], dtype=torch.double)
    ratio = (d.log_prob(actions)-old).exp()
    require((ratio.detach()-1).abs().max() <= 1e-5, "Not at rollout policy")
    weights = batch_weights(torch.from_numpy(buf.advantages[:, 0]), batch_size, seed)
    exact = float(torch.autograd.grad((weights*ratio).sum(), head.gate)[0].item())/GATE_SCALE
    with torch.no_grad():
        hint = x[:, 1:, 68].double()
        on = b.branch[:, 1].isfinite() & (hint.amax(1) > 0)
        roll = actions[:, 1].bool()
        if head.split:
            grad = hint.amax(1)*(roll.double()-d.branch[:, 1].exp())
        else:
            plain = head.distribution(x, b)
            expected = (hint*plain.roll.exp()).sum(1)
            actual = (hint*d.roll.exp()).sum(1)
            chosen = hint[torch.arange(len(x)), actions[:, 0]-1]
            grad = (roll.double()-d.branch[:, 1].exp())*expected + roll*(chosen-actual)
        delta = weights*ratio*grad
        require(abs(float(delta.sum())-exact) < 1e-7 and not delta[~on].any(), "Gradient mismatch")
        good = torch.zeros_like(on)
        for p in payments:
            good[p["launch"]-1] = True
        masks = dict(effective=good, other_roll=roll & ~good, stop=actions[:, 0] == 0,
                     walk=~roll & (actions[:, 0] != 0))
        return dict(total=exact, grouped={name: dict(n=int((mask & on).sum()),
                    gradient=float(delta[mask & on].sum())) for name, mask in masks.items()})


def run(root):
    records = rp.load_json(root/"final.json")
    result = {}
    for arm in ARMS:
        loop = Pilot(arm, root.resolve().as_posix())
        for a, name, mode, seed in schedule():
            if arm != a or mode != "train":
                continue
            key = a+"/"+name
            record = records[key]
            folder = root/key/str(record["attempt"])
            check_file(folder/"accepted.json", record["digest"])
            info = rp.load_json(folder/"accepted.json")
            check_file(folder/"episode.jsonl", info["files"]["episode.jsonl"])
            rows = rp.read_rows(folder/"episode.jsonl")
            summary = attribute(loop, rows, seed, record["update"]["batch_size"])
            require(sum(v["n"] for v in summary["grouped"].values()) == record["stats"]["hint"],
                    "Missing hint")
            result[key] = summary
            loop.restore(folder, expected=record["checkpoint"])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Require assertions")
    rp.save_new_json(args.output, run(args.root))
    print("Verified timing gradients in 16 episodes")
