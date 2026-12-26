"""Fixed-frame preflight and final comparisons. No optimizer or network access."""
import argparse
from pathlib import Path

import torch

from scripts.adr170_weight import inputs, metrics
from scripts.adr173_direction import ARMS, Pilot, require, rp


@torch.no_grad()
def inspect(root, trained=False):
    x, cases, threat, quiet, _, prior = inputs()
    labels = dict(prior["events"], clean="evaluation", contact="contact", stop="stop")
    loops = {arm: Pilot(arm, root.resolve().as_posix()) for arm in ARMS}
    out = {}
    for train in [False, True]:
        pairs = []
        for arm, loop in loops.items():
            b = loop.base(x, [0]*len(x), train)
            d = loop.trial.distribution(loop.learner.head, x, b, training=train)
            pairs.append(d)
            if arm == "independent":
                require((b.roll.exp()-.125).abs().max() < 1e-12, "Legacy roll leak")
            if not train:
                require((d.joint()-b.joint()).abs().max() < 1e-12, "Initial residual drift")
        a, b = pairs
        require(torch.equal(a.walk, b.walk) and torch.equal(a.branch, b.branch)
                and (a.joint()[:, :, 0]-b.joint()[:, :, 0]).abs().max() < 1e-12,
                "Initial gates or walks differ")
        if not train:
            original = a
    for arm, loop in loops.items():
        if trained:
            rec = rp.load_json(root/"final.json")[arm+"/train08"]
            loop.restore(root/arm/"train08"/str(rec["attempt"]), expected=rec["checkpoint"])
            require(loop.learner.episodes == 8, "Wrong checkpoint")
        base = loop.base(x, [0]*len(x), False)
        dist = loop.learner.head.distribution(x, base)
        require(torch.equal(dist.walk, original.walk), "Conditional walk drift")
        data = metrics(dist, original, cases, labels, threat, quiet)
        data["rolls"] = int(dist.mode()[:1727, 1].sum())
        data["top_direction_mean"] = float(dist.roll[:1727].exp().amax(1).mean())
        out[arm] = data
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--trained", action="store_true")
    args = p.parse_args()
    data = inspect(args.root, args.trained)
    rp.save_new_json(args.output, data)
    for arm, info in data.items():
        print(arm, info["rolls"], info["threat"], info["quiet"], info["counts"])
