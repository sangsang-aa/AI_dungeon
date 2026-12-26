"""Aggregated live counts and frozen policy checks for a verified ADR-173 run."""
import argparse
from pathlib import Path

import torch

from scripts.adr173_check import inspect
from scripts.adr173_direction import ARMS, Pilot, check_file, require, rp, schedule
from etg_gym.roll_credit_audit import audit_windows
from scripts.adr171_report import screen, totals


def explain(dist):
    """Count which term prevents a roll from winning a joint argmax, including ties."""
    p = dist.joint()
    best_walk = p[:, :, 0].amax(1)
    mass = dist.branch[:, 1].exp()
    chosen = dist.mode()[:, 1].bool()
    limited = (mass <= best_walk) & ~chosen
    return dict(frames=len(p), gate=int(limited.sum()),
                spread=int((~limited & ~chosen).sum()), selected=int(chosen.sum()),
                mass_sum=float(mass.sum()), top_sum=float(dist.roll.exp().amax(1).sum()))


@torch.no_grad()
def deterministic(loop, rows, stats):
    ids = [i for i in range(1, len(rows)) if not rows[i]["lock"]
           and any(row[68] > 0 for row in rows[i-1]["obs"][1:])]
    require(len(ids) == stats["hint"], "Hint frame mismatch")
    if not ids:
        return dict(frames=0, gate=0, spread=0, selected=0, mass_sum=0., top_sum=0.)
    x = torch.tensor([rows[i-1]["obs"] for i in ids], dtype=torch.float32)
    dist = loop.learner.head.distribution(x, loop.base(x, [0]*len(x), False))
    require(dist.mode().tolist() == [rows[i]["action"] for i in ids], "Action mismatch")
    outcome = explain(dist)
    require(outcome["selected"] == stats["hint_roll"] and
            sum(outcome[k] for k in ("gate", "spread", "selected")) == len(ids), "Hint totals")
    return outcome


@torch.no_grad()
def success_cases(root, arm, records):
    loop = Pilot(arm, root.resolve().as_posix())
    initial = loop.learner.head
    obs, actions, cases, decisions = [], [], [], {}
    for key, rec in records.items():
        if not key.startswith(arm+"/"):
            continue
        folder = root/key/str(rec["attempt"])
        check_file(folder/"accepted.json", rec["digest"])
        info = rp.load_json(folder/"accepted.json")
        check_file(folder/"episode.jsonl", info["files"]["episode.jsonl"])
        rows = rp.read_rows(folder/"episode.jsonl")
        if info["mode"] == "train":
            loop.restore(folder, expected=rec["checkpoint"])
        else:
            require(info["parent"] == loop.parent and not rec["update"], "Evaluation parent drift")
            if info["mode"] == "det":
                decisions[key] = deterministic(loop, rows, rec["stats"])
        good = [w for w in audit_windows(rows) if w["clean"]]
        require(len(good) == rec["stats"]["effective"], "Incorrect effective count")
        for w in good:
            i = w["step"]
            require(rows[i]["action"][1] == 1 and not rows[i]["lock"], "Invalid launch")
            obs.append(rows[i-1]["obs"])
            actions.append(rows[i]["action"])
            cases.append(dict(key=key, mode=info["mode"], step=i, direction=rows[i]["action"][0]))
    if cases:
        x = torch.tensor(obs, dtype=torch.float32)
        a = torch.tensor(actions, dtype=torch.long)
        base = loop.base(x, [0]*len(x), False)
        final = loop.learner.head.distribution(x, base)
        for n, d in (("before", initial.distribution(x, base)), ("after", final)):
            p = d.log_prob(a).exp()
            conditional = d.roll.exp()
            m = d.mode()
            for i, case in enumerate(cases):
                case[n] = dict(prob=float(p[i]), mode=m[i].tolist(), chosen=bool((m[i] == a[i]).all()),
                               conditional=float(conditional[i, a[i, 0]-1]), gate=float(d.branch[i, 1].exp()))
    return cases, decisions


def run(root):
    records = rp.load_json(root/"final.json")
    require(list(records) == [a+"/"+n for a, n, _, _ in schedule()], "Incomplete schedule")
    fixed = inspect(root, trained=True)
    result = dict(source=rp.sha256(root/"final.json"), script=rp.sha256(Path(__file__)),
                  fixed=fixed, arms={})
    for arm in ARMS:
        groups = {mode: [records[a+"/"+n] for a, n, m, _ in schedule() if a == arm and mode == m]
                  for mode in ("train", "det", "sample")}
        stats = {k: totals(v) for k, v in groups.items()}
        require(stats["train"]["episodes"] == 8 and stats["train"]["paid"] == .5*stats["train"]["effective"],
                "Training payments")
        for mode in ("det", "sample"):
            require(stats[mode]["paid"] == stats[mode]["potential"] == stats[mode]["fees"]
                    == stats[mode]["modified"] == 0, "Exploration or bonus during evaluation")
        updates = [r["update"] for r in groups["train"]]
        require(all(any(u[k] > 0 for u in updates) for k in ("head_change", "gate_change", "value_change")),
                "No parameter change")
        cases, decisions = success_cases(root, arm, records)
        stats.update(candidate=screen(stats["det"], stats["sample"]), successes=cases, decisions=decisions,
                     timing=[u["timing"] for u in updates], direction=updates[-1]["safety"],
                     kl=max(max(u["train_kl"], u["raw_kl"]) for u in updates),
                     changes=sum(u["mode_changes"] for u in updates))
        result["arms"][arm] = stats
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Require assertions")
    rp.save_new_json(args.output, run(args.root))
    print("Checked 24 episodes, effective decisions and fixed cases")
