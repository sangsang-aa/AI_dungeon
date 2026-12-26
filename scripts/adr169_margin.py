"""Track roll direction margins on fixed observations, without running an environment."""
import argparse
from pathlib import Path

import torch

from scripts.adr168_prior import (ARMS, CASES, Pilot, ROOT, SOURCE, check_file, collect,
                                  reference, require, rp, variant)

PREVIOUS = rp.ROOT / "artifacts/adr168_prior/check_20261226/report.json"
DIGEST = "00a16c388d514149734ba73570dd5892d4ee340bca1f347bbb298c3837fd9f6b"


def margins(logq):
    """Each direction competes against the strongest *different* direction."""
    require(logq.ndim == 2 and logq.shape[1] == 8 and torch.isfinite(logq).all(),
            "Expected eight finite log probabilities per state")
    first, second = logq.topk(2, dim=1).values.unbind(1)
    rival = torch.where(logq == first[:, None], second[:, None], first[:, None])
    gap = logq - rival
    require(((gap > 0).sum(1) <= 1).all(), "Multiple unique winners")
    return gap


def inspect(d, cases, subsets):
    q = d.roll.exp()
    gap = margins(d.roll)
    mode = d.mode()
    joint = d.joint()
    result = {}
    for key, (i, direction) in cases.items():
        info = dict(mode=mode[i].tolist(), gate=float(d.branch[i, 1].exp()),
                    stop=float(joint[i, 0, 0]), direction=direction)
        if direction:
            j = direction-1
            others = q[i].clone()
            others[j] = -1
            rival = int(others.argmax())
            require(abs(float((q[i, j]/others[rival]).log()-gap[i, j])) < 1e-11,
                    "Direction probability ratio mismatch")
            info.update(rank=1+int((others > q[i, j]).sum()), margin=float(gap[i, j]),
                        rival=rival+1, joint=float(joint[i, direction, 1]), q=float(q[i, j]))
        result[key] = info
    counts = {}
    for k, ids in subsets.items():
        g = gap[ids]
        counts[k] = dict(n=len(ids), wins=(g > 0).sum(0).tolist(),
                         ties=int((g.max(1).values == 0).sum()),
                         mean_q=q[ids].mean(0).tolist())
    return dict(cases=result, counts=counts)


def cross_check(result, previous, own):
    for key, old in list(previous["examples"].items()) + list(previous["cases"].items()):
        now = result["cases"][key]
        require(now["mode"] == old["mode"] and abs(now["gate"]-old["gate"]) < 1e-7
                and abs(now["stop"]-old["stop"]) < 1e-7, "Prior mode or gate mismatch")
        if "rank" in old:
            require(now["rank"] == old["rank"] and abs(now["joint"]-old["joint"]) < 1e-7
                    and (now["margin"] > 0) == old["unique_top"], "Prior direction mismatch")
    require(set(previous["cases"]) == set(own), "Event list mismatch")


def transfer(state, successes, contacts):
    require(len(successes) == 2 and len(contacts) == 3, "Incomplete independent controls")
    c = state["cases"]
    quiet = state["counts"]["quiet"]
    return (all(c[k]["margin"] > 0 and quiet["wins"][c[k]["direction"]-1]*2 < quiet["n"]
                for k in successes) and all(c[k]["margin"] <= 0 for k in contacts))


@torch.no_grad()
def run():
    check_file(ROOT/"final.json", SOURCE)
    check_file(PREVIOUS, DIGEST)
    old = rp.load_json(PREVIOUS)
    records = rp.load_json(ROOT/"final.json")
    fixed, index, threat, quiet = reference()
    require((len(quiet), len(threat)) == (1635, 45), "Reference subsets changed")
    cases = {key: (index[label, i], direction) for key, (label, i, direction) in CASES.items()}
    observations, own, events = [fixed], {}, {}
    offset = len(fixed)
    for arm in ARMS:
        x, rows = collect(Pilot(arm, ROOT.resolve().as_posix()), arm, records)
        own[arm] = []
        for key, event, direction in rows:
            own[arm].append(key)
            events[key] = event
            cases[key] = (offset, direction)
            offset += 1
        if x:
            observations.append(torch.tensor(x, dtype=fixed.dtype))
    require(len(events) == 16 and len(cases) == 19, "Unexpected event count")
    x = torch.cat(observations)
    out = dict(script=rp.sha256(Path(__file__)), source=SOURCE, previous=DIGEST,
               events=events, arms={})
    for arm in ARMS:
        loop = Pilot(arm, ROOT.resolve().as_posix())
        base = loop.base(x, [0]*len(x), False)
        history = {"full": [], "removed": []}
        for n in range(7):
            if n:
                key = f"{arm}/train{n:02d}"
                record = records[key]
                folder = ROOT/key/str(record["attempt"])
                loop.restore(folder, expected=record["checkpoint"])
            require(loop.learner.episodes == n, "Wrong checkpoint order")
            head = loop.learner.head
            trained = loop.trial.distribution(head, x, base, training=False)
            for name, scale in (("full", 1.), ("removed", 0.)):
                d = variant(base, trained, head(x).to(base.roll), scale)
                if not n and not scale:
                    require((margins(d.roll) == 0).all(), "Unexpected initial preference")
                state = inspect(d, cases, dict(quiet=quiet, threat=threat))
                if n == 6:
                    cross_check(state, old["arms"][arm][name], own[arm])
                history[name].append(state)
        out["arms"][arm] = history
    independent = ["clean"]+[k for k, v in events.items() if v == "evaluation"]
    contacts = ["contact"]+[k for k, v in events.items() if v == "contact" and "/sample/" in k]
    out["transfer"] = {k: transfer(v[-1], independent, contacts)
                       for k, v in out["arms"]["gate"].items()}
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Require assertions")
    rp.save_new_json(args.output, run())
    print("Verified three histories, 19 decisions and 1727 frozen frames")
