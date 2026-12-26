"""Read-only checks on previous observations, no training or network access."""
import argparse
from pathlib import Path

import torch

from scripts.adr170_weight import inputs, metrics
from scripts.adr171_split import ARMS, GATE_SCALE, Pilot, require, rp


@torch.no_grad()
def inspect(experiment, *, trained=False):
    x, cases, threat, quiet, _, prior = inputs()
    labels = dict(prior["events"], clean="evaluation", contact="contact", stop="stop")
    data = {}
    for arm in ARMS:
        loop = Pilot(arm, experiment.resolve().as_posix())
        if trained:
            rec = rp.load_json(experiment/"final.json")[arm+"/train08"]
            loop.restore(experiment/arm/"train08"/str(rec["attempt"]), expected=rec["checkpoint"])
            require(loop.learner.episodes == 8, "Wrong evaluation checkpoint")
        head = loop.learner.head
        base = loop.base(x, [0]*len(x), False)
        dist = head.distribution(x, base)
        data[arm] = metrics(dist, base, cases, labels, threat, quiet)
        if not trained:
            require((dist.joint()-base.joint()).abs().max() < 1e-12
                    and torch.equal(dist.mode(), base.mode()), "Initial drift")
            head.gate.fill_(8/GATE_SCALE)
            dist = head.distribution(x, base)
            require((dist.joint()[quiet]-base.joint()[quiet]).abs().max() < 1e-12, "Quiet drift")
            prior_score = x[:, 1:, 68].double()*8
            if arm == "split":
                prior_score = prior_score.amax(1, keepdim=True).expand_as(prior_score)
            ref = base.joint().clone()
            ref[:, 1:, 1] *= prior_score.exp()
            ref /= ref.sum((1, 2), keepdim=True)
            require((dist.joint()-ref).abs().max() < 1e-12, "Position mismatch")
            data[arm+"_probe"] = metrics(dist, base, cases, labels, threat, quiet)
        chosen = dist.mode()
        ids = torch.tensor(threat)
        ids = ids[chosen[ids, 1] == 1]
        a = x[ids, chosen[ids, 0]]
        data[arm if trained else arm+"_probe"]["risk"] = dict(
            close=int((a[:, 67] <= .1).sum()), landing=int((a[:, 66] <= .1).sum()),
            late=int((a[:, 69] > 0).sum()))
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("experiment", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--trained", action="store_true")
    args = parser.parse_args()
    data = inspect(args.experiment, trained=args.trained)
    rp.save_new_json(args.output, data)
    for key, item in data.items():
        print(key, item["counts"], item["threat"], item["quiet"], item.get("risk"))
