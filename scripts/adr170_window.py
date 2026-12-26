"""Post-hoc counterfactual: move only the early-overlap score across normalization."""
import argparse
from pathlib import Path

import torch

from scripts.adr170_weight import (Pilot, ROOT, inputs, metrics, place, require, rp, screen,
                                   check_file)

MAIN = "9d90776048d5fbf268bc2cc1ba9ed4fb9c53e1e7096c4cfdf4b5b7c8ceb341cb"


def adjust(trained, overlap, old, new):
    require((overlap >= 0).all() and (overlap <= 1).all() and overlap.shape == trained.roll.shape,
            "Unexpected overlap")
    return place(trained, trained.roll, torch.zeros_like(trained.roll),
                 overlap.double()*(new-old))


@torch.no_grad()
def run(source):
    check_file(source, MAIN)
    main = rp.load_json(source)
    x, cases, threat, quiet, records, prior = inputs()
    loop = Pilot("gate", ROOT.resolve().as_posix())
    for n in range(1, 7):
        key = f"gate/train{n:02d}"
        rec = records[key]
        loop.restore(ROOT/key/str(rec["attempt"]), expected=rec["checkpoint"])
    head = loop.learner.head
    base = loop.base(x, [0]*len(x), False)
    trained = loop.trial.distribution(head, x, base, training=False)
    old = float(head.weight[68])
    require(old == main["weights"]["6"][68] < 0 and not x[quiet, 1:, 68].any(), "Baseline drift")
    labels = dict(prior["events"], clean="evaluation", contact="contact", stop="stop")
    ref = main["trials"]["1/raw/local"]
    control = trained.mode()
    out = dict(source=MAIN, script=rp.sha256(Path(__file__)), trials={}, overlap={
        key: x[i, 1:, 68].tolist() for key, (i, _) in cases.items()})
    for name, w in (("original", old), ("flip", -old), ("zero", 0.), ("negative", -8.),
                    ("8", 8.), ("16", 16.), ("32", 32.), ("64", 64.)):
        for pos, d in adjust(trained, x[:, 1:, 68], old, w).items():
            m = metrics(d, trained, cases, labels, threat, quiet)
            now = d.mode()
            require((d.joint()[quiet]-trained.joint()[quiet]).abs().max() < 1e-12
                    and torch.equal(now[quiet], control[quiet]), "Changed quiet decision")
            if name == "original":
                require((d.joint()-trained.joint()).abs().max() < 1e-12
                        and torch.equal(now, control), "Changed original")
            ids = torch.tensor(threat)
            ids = ids[(now[ids, 1] == 1) & (now[ids] != control[ids]).any(1)]
            chosen = x[ids, now[ids, 0]]
            late = chosen[:, 69] > 0
            close = chosen[:, 67] <= .1
            m.update(candidate=screen(m, ref), changed_rolls=len(ids), late=int(late.sum()),
                     close=int(close.sum()), either=int((late | close).sum()),
                     threat_kl=float((trained.joint()[threat] *
                         (trained.log_joint()[threat]-d.log_joint()[threat]).nan_to_num()).sum((1, 2)).mean()))
            out["trials"][name+"/"+pos] = m
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Require assertions")
    rp.save_new_json(args.output, run(args.source))
    print("Verified 16 post-hoc settings")
