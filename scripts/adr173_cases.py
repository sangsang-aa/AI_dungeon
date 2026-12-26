"""Read-only, outcome-selected comparison on the independent arm's own successful rolls."""
import argparse
from pathlib import Path
from statistics import mean, median

import torch

from scripts.adr173_direction import Pilot, check_file, require, rp


@torch.no_grad()
def compare(folder):
    root = folder/"run"
    report = rp.load_json(folder/"report.json")
    check_file(root/"final.json", report["source"])
    records = rp.load_json(root/"final.json")
    cases = [c for c in report["arms"]["independent"]["successes"] if c["mode"] == "train"]
    require(len(cases) == report["arms"]["independent"]["train"]["effective"] > 0, "Case count")
    inputs = []
    for c in cases:
        rec = records[c["key"]]
        base = root/c["key"]/str(rec["attempt"])
        check_file(base/"accepted.json", rec["digest"])
        check_file(base/"episode.jsonl", rp.load_json(base/"accepted.json")["files"]["episode.jsonl"])
        rows = rp.read_rows(base/"episode.jsonl")
        i = c["step"]
        require(not rows[i]["lock"] and rows[i]["action"] == [c["direction"], 1], "Action mismatch")
        inputs.append(rows[i-1]["obs"])
    x = torch.tensor(inputs, dtype=torch.float32)
    a = torch.tensor([[c["direction"], 1] for c in cases])
    identity = root.resolve().as_posix()
    legacy, fresh = (Pilot(arm, identity) for arm in ("inherit", "independent"))

    def dist(loop):
        return loop.learner.head.distribution(x, loop.base(x, [0]*len(x), False))

    old, initial = dist(legacy), dist(fresh)
    require(torch.equal(old.walk, initial.walk) and torch.equal(old.branch, initial.branch), "Initial drift")
    rec = records["independent/train08"]
    fresh.restore(root/"independent/train08"/str(rec["attempt"]), expected=rec["checkpoint"])
    result = dict(cases=[dict(key=c["key"], step=c["step"], direction=c["direction"]) for c in cases])
    for name, d in (("legacy", old), ("before", initial), ("after", dist(fresh))):
        values = d.log_prob(a).exp().tolist()
        if name != "legacy":
            require(all(abs(c[name]["prob"]-v) < 1e-10 for c, v in zip(cases, values)), "Probability drift")
        for row, v in zip(result["cases"], values):
            row[name] = v
        result[name] = dict(mean=mean(values), median=median(values),
                            selected=int((d.mode() == a).all(1).sum()))
    for start, end in (("legacy", "before"), ("before", "after")):
        result[start+"_to_"+end] = sum(r[end] > r[start] for r in result["cases"])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = compare(args.folder)
    rp.save_new_json(args.output, data)
    print({k: v for k, v in data.items() if k != "cases"})
