"""Read-only prior ablation on the fixed ADR-166 and verified ADR-167 observations."""
import argparse
from pathlib import Path

import torch

from scripts.adr167_report import (ARMS, CASES, Pilot, REFERENCES, audit_windows,
                                   check_file, reference, require, rp, schedule)

ROOT = rp.ROOT / "artifacts/adr167_pilot/check_20261226_1445/run"
SOURCE = "1ef0ec19e0e40125a78f72348f62c87b654ad71fe26f59df6945f01d0f0acf6a"
SCALES = {"full": 1., "half": .5, "quarter": .25, "removed": 0., "reset": None}


def variant(base, trained, correction, scale):
    require(scale in SCALES.values() and torch.isfinite(base.roll).all()
            and torch.isfinite(trained.branch).all(), "Expected unlocked actions")
    require(correction.shape == base.roll.shape and torch.isfinite(correction).all(),
            "Bad direction scores")
    logits = torch.zeros_like(base.roll) if scale is None else base.roll * scale + correction
    d = trained.replace_roll(logits)
    # Independent joint in probability space, including the forbidden stop-roll cell.
    q = torch.ones_like(base.roll) if scale is None else base.roll.exp().pow(scale) * correction.exp()
    j = trained.joint().clone()
    j[:, 1:, 1] = q / q.sum(1, keepdim=True) * trained.branch[:, 1:].exp()
    require(torch.allclose(j, d.joint(), atol=1e-12, rtol=0.)
            and (j.sum((1, 2))-1).abs().max() < 1e-12
            and torch.equal(trained.walk, d.walk) and torch.equal(trained.branch, d.branch),
            "Joint probability drift")
    if scale == 1:
        require(torch.equal(trained.mode(), d.mode())
                and (trained.joint()-d.joint()).abs().max() < 1e-12, "Baseline drift")
    return d


def decision(d, i, direction):
    w = float(d.walk[i].max().exp())
    q = d.roll[i].exp()
    top = float(q.max())
    r = float(d.branch[i, 1].exp())
    a = d.mode()[i].tolist()
    item = dict(mode=a, gate=r, stop=float(d.joint()[i, 0, 0]),
                best_q=top, best_threshold=w/(w+top), top_ties=int((q == top).sum()))
    if direction:
        p = float(q[direction-1])
        item.update(rank=int((q > p).sum())+1, ties=int((q == p).sum()), joint=r*p,
                    q=p, threshold=w/(w+p), unique_top=p == top and item["top_ties"] == 1,
                    selected=a == [direction, 1] and item["top_ties"] == 1 and r*p > (1-r)*w)
    return item


def collect(loop, arm, records):
    rows_x, cases = [], []
    for label, name, mode, seed in schedule():
        if label != arm:
            continue
        key = arm+"/"+name
        rec = records[key]
        path = ROOT/key/str(rec["attempt"])
        check_file(path/"accepted.json", rec["digest"])
        episode = rp.load_json(path/"accepted.json")
        require(episode["seed"] == seed and episode["mode"] == mode
                and episode["parent"] == loop.parent, "Unexpected source")
        check_file(path/"episode.jsonl", episode["files"]["episode.jsonl"])
        rows = rp.read_rows(path/"episode.jsonl")
        good = {w["step"] for w in audit_windows(rows) if w["clean"]}
        contacts = {e["step"] for e in episode["stats"]["rolls"] if e["contact"]}
        stops = {i for i, r in enumerate(rows) if r["action"] == [0, 0] and r["info"]["damage_taken"]}
        s = rec["stats"]
        require((len(good), len(contacts), len(stops)) == (s["effective"], s["contacts"], s["stop_hits"])
                and not good & contacts, "Event counts changed")
        for i in sorted(good | contacts | stops):
            direction, button = rows[i]["action"]
            require(i > 0 and not rows[i]["lock"] and bool(button) == (i not in stops)
                    and bool(direction) == bool(button), "Invalid event")
            event = ("stop" if i in stops else "contact" if i in contacts else
                     "success" if mode == "train" else "evaluation")
            cases.append((key+"/"+str(i), event, direction))
            rows_x.append(rows[i-1]["obs"])
        if mode == "train":
            loop.restore(path, expected=rec["checkpoint"])
        else:
            require(rec["checkpoint"] is None and rec["update"] is None, "Unexpected update")
    require(loop.learner.episodes == 6, "Wrong checkpoint")
    return rows_x, cases


def counts(d, trained, subset):
    a, old = d.mode()[subset], trained.mode()[subset]
    roll = a[:, 1].bool()
    prev = old[:, 1].bool()
    return dict(n=len(subset), rolls=int(roll.sum()), stops=int((a[:, 0] == 0).sum()),
                retained=int(((a == old).all(1) & prev).sum()), added=int((roll & ~prev).sum()),
                changed=int((a != old).any(1).sum()))


def screen(control, test):
    def selected(v, kind):
        return {k for k, s in v["cases"].items() if s["event"] == kind and s["selected"]}
    return (bool(selected(test, "success") - selected(control, "success"))
            and len(selected(test, "contact")) <= len(selected(control, "contact"))
            and test["quiet"]["rolls"] <= control["quiet"]["rolls"]
            and test["threat"]["stops"] <= control["threat"]["stops"]
            and selected(control, "evaluation") <= selected(test, "evaluation"))


@torch.no_grad()
def run():
    check_file(ROOT/"final.json", SOURCE)
    records = rp.load_json(ROOT/"final.json")
    require(list(records) == [a+"/"+n for a, n, _, _ in schedule()], "Wrong schedule")
    fixed, indices, threat, quiet = reference()
    result = dict(source=SOURCE, frozen=REFERENCES, script=rp.sha256(Path(__file__)), arms={})
    for arm in ARMS:
        loop = Pilot(arm, ROOT.resolve().as_posix())
        extra, cases = collect(loop, arm, records)
        x = torch.cat([fixed, torch.tensor(extra, dtype=fixed.dtype)]) if extra else fixed
        base = loop.base(x, [0]*len(x), False)
        head = loop.learner.head
        trained = loop.trial.distribution(head, x, base, training=False)
        scores = head(x).to(base.roll)
        results = {}
        for name, scale in SCALES.items():
            d = variant(base, trained, scores, scale)
            events = {key: dict(event=event, direction=direction, **decision(d, i, direction))
                      for i, (key, event, direction) in enumerate(cases, len(fixed))}
            examples = {k: decision(d, indices[label, i], direction)
                        for k, (label, i, direction) in CASES.items()}
            item = dict(cases=events, examples=examples, all=counts(d, trained, list(range(len(fixed)))),
                        threat=counts(d, trained, threat), quiet=counts(d, trained, quiet))
            results[name] = item
            item["candidate"] = screen(results["full"], item)
        result["arms"][arm] = results
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Require assertions")
    rp.save_new_json(args.output, run())
    print("Verified 24 pilot and 7 frozen episodes")
