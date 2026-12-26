"""ADR-170: frozen sensitivity analysis of roll scores and normalization order."""
import argparse
from pathlib import Path

import torch

from etg_gym.roll_gate import shift_gate
from scripts.adr168_prior import (ARMS, CASES, Pilot, ROOT, SOURCE, check_file, collect,
                                  reference, require, rp)

PREVIOUS = rp.ROOT / "artifacts/adr169_margin/check_20261226/report.json"
DIGEST = "400123f72ee4235817f7803812a7392048aff3a4b48d874eac496f909d6f7bd4"
GAINS = {"raw": (0, 71, 1), "all100": (0, 71, 100), "all1000": (0, 71, 1000),
         "geometry": (65, 71, 1000), "window": (68, 70, 1000)}
GROUPS = {"walk_risk": [0, 1, 2, 3, 4], "walking": list(range(5, 16)),
          "lag1": list(range(16, 32)), "lag3": list(range(32, 48)),
          "lag6": list(range(48, 64)), "clock": [64], "travel": [65],
          "landing": [66], "closest": [67], "overlap": [68], "late": [69], "wall": [70]}


def inputs():
    check_file(ROOT/"final.json", SOURCE)
    check_file(PREVIOUS, DIGEST)
    prior = rp.load_json(PREVIOUS)
    records = rp.load_json(ROOT/"final.json")
    fixed, index, threat, quiet = reference()
    cases = {key: (index[label, step], direction) for key, (label, step, direction) in CASES.items()}
    frames = [fixed]
    count = len(fixed)
    for arm in ARMS:
        extra, labels = collect(Pilot(arm, ROOT.resolve().as_posix()), arm, records)
        for key, event, direction in labels:
            require(prior["events"][key] == event, "Unexpected event")
            cases[key] = (count, direction)
            count += 1
        if extra:
            frames.append(torch.tensor(extra, dtype=fixed.dtype))
    require((len(cases), count, len(quiet), len(threat)) == (19, 1743, 1635, 45), "Wrong frames")
    return torch.cat(frames), cases, threat, quiet, records, prior


def contributions(x, direction, before, after, old, new):
    a, b = old["rival"], new["rival"]
    require(direction not in (a, b) and 1 <= direction <= 8, "Invalid competitor")
    diff = x[direction].double() - x[a].double()
    initial = diff * before.double()
    delta = diff * (after.double()-before.double())
    switch = float((x[a].double()-x[b].double()) @ after.double())
    error = max(abs(float(initial.sum())-old["margin"]),
                abs(float((initial+delta).sum())+switch-new["margin"]))
    require(error < 1e-7 and switch <= 1e-7, "Direction decomposition error")
    groups = {name: float(delta[ids].sum()) for name, ids in GROUPS.items()}
    require(abs(sum(groups.values())-float(delta.sum())) < 1e-12, "Column mismatch")
    return dict(direction=direction, before_rival=a, after_rival=b, before=old["margin"],
                after=new["margin"], delta=delta.tolist(), fixed_change=float(delta.sum()),
                groups=groups, switch=switch, error=error)


def reweight(x, weight, name):
    start, end, factor = GAINS[name]
    w = weight.double().clone()
    w[start:end] *= factor
    scores = x[:, 1:].double() @ w
    return scores-scores.mean(1, keepdim=True)


def place(trained, anchor, initial, changed):
    """Only the joint variant passes the change in total roll mass to the gate."""
    require(torch.isfinite(trained.branch).all() and torch.isfinite(anchor).all()
            and torch.isfinite(changed).all(), "Unlocked finite inputs required")
    raw = (anchor+initial).log_softmax(1)
    extra = changed-initial
    logits = raw+extra
    local = trained.replace_roll(logits)
    joint = shift_gate(local, logits.logsumexp(1))
    # Reconstruct by a separate flat normalization over nine walks and eight rolls.
    flat = torch.cat([trained.walk+trained.branch[:, :1], logits+trained.branch[:, 1:]], 1).softmax(1)
    j = joint.joint()
    require(torch.allclose(flat, torch.cat([j[:, :, 0], j[:, 1:, 1]], 1), atol=1e-12, rtol=0.)
            and torch.equal(local.roll, joint.roll), "Normalization mismatch")
    for d in (local, joint):
        p = d.joint()
        require(torch.isfinite(p).all() and (p.sum((1, 2))-1).abs().max() < 1e-12
                and not p[:, 0, 1].any() and torch.equal(d.walk, trained.walk),
                "Invalid joint or conditional walk drift")
    return {"local": local, "joint": joint}


def metrics(d, baseline, cases, kinds, threat, quiet):
    j, mode = d.joint(), d.mode()
    roll = d.branch[:, 1].exp()
    def summary(ids):
        return dict(rolls=int(mode[ids, 1].sum()), stops=int((mode[ids, 0] == 0).sum()),
                    mean=float(roll[ids].mean()))
    events = {}
    for key, (i, direction) in cases.items():
        button = int(direction != 0)
        p = j[i, direction, button]
        top = (j[i] == j[i].max()).sum()
        events[key] = dict(kind=kinds[key], probability=float(p), mode=mode[i].tolist(),
                           rank=1+int((j[i] > p).sum()), gate=float(roll[i]),
                           direction_rank=1+int((j[i, :, 1] > p).sum()) if direction else None,
                           selected=bool(p == j[i].max() and top == 1))
    counts = {kind: sum(e["selected"] for e in events.values() if e["kind"] == kind)
              for kind in set(kinds.values())}
    base_lp, lp = baseline.log_joint()[:1727], d.log_joint()[:1727]
    diff = (base_lp-lp).masked_fill(~base_lp.isfinite(), 0.)
    kl = (base_lp.exp()*diff).sum((1, 2))
    require(kl.min() > -1e-10 and torch.isfinite(kl).all(), "Invalid KL")
    return dict(events=events, counts=dict(sorted(counts.items())), threat=summary(threat),
                quiet=summary(quiet), kl=float(kl.mean()), maximum_kl=float(kl.max()))


def screen(v, ref):
    return (v["counts"]["evaluation"] == 2 and v["counts"]["contact"] == 0
            and v["counts"]["stop"] <= ref["counts"]["stop"]
            and v["threat"]["stops"] <= ref["threat"]["stops"]
            and v["quiet"]["rolls"] <= ref["quiet"]["rolls"]
            and v["quiet"]["mean"] <= ref["quiet"]["mean"]+1e-12)

@torch.no_grad()
def run():
    x, cases, threat, quiet, records, prior = inputs()
    loop = Pilot("gate", ROOT.resolve().as_posix())
    base = loop.base(x, [0]*len(x), False)
    policy = loop.model.policy
    with policy.locked([0]*len(x)), policy.mixed(False):
        legacy = policy.get_distribution(x)
        move = legacy.move.logits[:, 1:].double()
        button = legacy.roll.logits[:, 1:, 1].double()
    require(torch.allclose((move+button).log_softmax(1), base.roll, atol=1e-12, rtol=0.),
            "Legacy direction factors mismatch")
    states = prior["arms"]["gate"]
    weights = {}
    for n in range(1, 7):
        key = f"gate/train{n:02d}"
        rec = records[key]
        loop.restore(ROOT/key/str(rec["attempt"]), expected=rec["checkpoint"])
        if n in (2, 3, 6):
            weights[n] = loop.learner.head.weight.detach().clone()
    head = loop.learner.head
    trained = loop.trial.distribution(head, x, base, training=False)
    initial = head(x).double()
    initial -= initial.mean(1, keepdim=True)
    require((initial-reweight(x, weights[6], "raw")).abs().max() < 1e-7, "Linear score mismatch")
    attribution = {}
    for key, (i, direction) in cases.items():
        if not direction:
            continue
        old, new = (states["removed"][n]["cases"][key] for n in (2, 3))
        item = contributions(x[i], direction, weights[2], weights[3], old, new)
        final = states["full"][6]["cases"][key]
        j, k = direction-1, final["rival"]-1
        terms = [float(z[i, j]-z[i, k]) for z in (move, button, initial)]
        require(abs(sum(terms)-final["margin"]) < 1e-7, "Prior factor mismatch")
        item.update(final_rival=k+1, move=terms[0], button=terms[1], learned=terms[2])
        attribution[key] = item
    labels = dict(prior["events"], clean="evaluation", contact="contact", stop="stop")
    ref = metrics(trained, trained, cases, labels, threat, quiet)
    for key, item in ref["events"].items():
        known = states["full"][6]["cases"][key]
        require(known["mode"] == item["mode"]
                and abs(item["probability"]-known.get("joint", known["stop"])) < 1e-7,
                "Latest checkpoint disagrees with ADR-169")
    trials = {}
    for alpha in (1., .5, 0.):
        for name in GAINS:
            adjusted = initial if name == "raw" else reweight(x, weights[6], name)
            for location, d in place(trained, alpha*move+button, initial, adjusted).items():
                if alpha == 1 and name == "raw":
                    require((trained.joint()-d.joint()).abs().max() < 1e-12
                            and torch.equal(trained.mode(), d.mode()), "Control mismatch")
                m = metrics(d, trained, cases, labels, threat, quiet)
                m["candidate"] = screen(m, ref)
                trials[f"{alpha:g}/{name}/{location}"] = m
    return dict(script=rp.sha256(Path(__file__)), source=SOURCE, prior=DIGEST, weights= {
        str(n): w.tolist() for n, w in weights.items()}, attribution=attribution, trials=trials)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Require assertions")
    rp.save_new_json(args.output, run())
    print("Verified 30 settings, 19 decisions and 1727 frozen frames")
