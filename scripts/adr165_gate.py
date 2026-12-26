"""Fresh offline gate comparison and a separate frozen-frame sensitivity check."""
import argparse
import json
from pathlib import Path

import numpy as np
import torch

from etg_gym.roll_gate import GateLoop, behavior, shift_gate, kl_parts
from etg_gym.roll_loop import DLL, PLUGIN, SOURCE, WEIGHTS, DirectionLoop, check_file, rp
from scripts.adr154_walk import inputs
from scripts.adr164_loop import run_arm

PREV = rp.ROOT/"artifacts/adr164_loop/check_20261226_1350/repeat"
REF = rp.ROOT/"artifacts/adr159_exploration/check_20261226_1245/final.json"


def read_sets(record):
    check_file(REF, "e80a78d0a37e4af69d6c70abfdbbac9b06d9bd4717e266d464ff09916afddd0e")
    record(REF)
    data = rp.load_json(REF)
    sets = {"opportunity": [], "turn": [], "quiet": []}
    for group in ("147", "149"):
        for name, _, src, rec, _ in inputs(group):
            if not rec["training"]:
                continue
            check_file(src, data["sources"][str(src.relative_to(rp.ROOT))])
            record(src)
            frames = {f["step"]-1: f for f in data["frames"]["147_149"]
                      if f["episode"] == group+"/"+name and (not f["n"] or f["good"])}
            with src.open(encoding="utf8") as stream:
                for i, line in enumerate(stream):
                    if i not in frames:
                        continue
                    row, f = json.loads(line), frames.pop(i)
                    p = row["raw"]["player"]
                    assert not (p["rolling"] or p["invuln"] or p["dodge_cd"] > 0)
                    item = np.asarray(row["obs"], dtype=np.float32), f["good"]
                    if not f["n"]:
                        sets["quiet"].append(item)
                    else:
                        sets["opportunity"].append(item)
                        if f["previous"] and f["previous"] not in f["good"]:
                            sets["turn"].append(item)
            assert not frames
    assert len(sets["opportunity"]) == 495 and len(sets["turn"]) == 377
    assert len(sets["quiet"]) == sum(not f["n"] for f in data["frames"]["147_149"])
    return sets


@torch.no_grad()
def inspect(loop, items):
    observations, good = zip(*items)
    x = torch.from_numpy(np.stack(observations))
    base = loop.base(x, [0]*len(x), False)
    trial = loop.trial.distribution(loop.learner.head, x, base, training=False)
    error = float((trial.joint()-base.joint()).abs().max())
    assert error <= 1e-12 and torch.equal(trial.mode(), base.mode())
    target = torch.tensor([[i in g for i in range(9)] for g in good])
    best_roll = base.roll.argmax(1)+1
    possible = target.gather(1, best_roll[:, None]).sum()
    walk = base.walk.amax(1)+base.branch[:, 0]
    threshold = walk-base.branch[:, 1]-base.roll.amax(1)
    shifts = {}
    for delta in (0, 1, 2):
        dist = shift_gate(base, torch.full_like(threshold, delta))
        actions = dist.mode()
        assert torch.all((threshold-delta).abs() > 1e-12)
        assert torch.equal(actions[:, 1].bool(), threshold < delta)
        candidate = target.gather(1, actions[:, :1]).flatten() & actions[:, 1].bool()
        shifts[str(delta)] = dict(**behavior(dist), candidate=int(candidate.sum()),
                                  kl=kl_parts(base, dist)["flat"])
    quantiles = torch.quantile(threshold, torch.tensor([.1, .5, .9], dtype=torch.double))
    return dict(initial_error=error, candidate_ceiling=int(possible), shifts=shifts,
                threshold_p10_median_p90=quantiles.tolist(),
                blocked=int((walk > base.branch[:, 1]).sum()))


def outcomes(root, result):
    records = dict(zip(("train01", "train02"), result["train"], strict=True), **result["evaluation"])
    for mode, rec in records.items():
        rows = rp.read_rows(root/mode/"episode.jsonl")[1:]
        assert rec["stats"]["gae_error"] < 1e-5
        rec["free"] = sum(not r["lock"] for r in rows)
        rec["stops"] = sum(r["action"] == [0, 0] for r in rows)
        assert rec["free"] + rec["stats"]["locks"] == len(rows)
    return records


def run(root):
    check_file(PLUGIN, DLL)
    check_file(SOURCE, WEIGHTS)
    root.mkdir(parents=True, exist_ok=False)
    sources = {}

    def record(path):
        sources[str(path.relative_to(rp.ROOT))] = rp.sha256(path)

    for path in (Path(__file__).resolve(), rp.ROOT/"scripts/adr164_loop.py",
                 rp.ROOT/"scripts/adr154_walk.py", PREV/"final.json", PREV/"gate.json"):
        record(path)
    check_file(PREV/"final.json", "f67b8c4afb740932fcf6495df22d39cd005717f2f979b17170a6a3c2481665b2")
    check_file(PREV/"gate.json", "15b7f538c59830b8ead707abdca74a2bbd55f014add0970a003f89d021ae174d")
    previous = rp.load_json(PREV/"final.json")
    arms = {}
    for arm in ("original", "distance"):
        groups = {}
        for label, cls in (("frozen", DirectionLoop), ("gate", GateLoop)):
            folder = root/arm/label
            result = run_arm(folder, arm, loop_type=cls)
            records = outcomes(folder, result)
            groups[label] = result
            if label == "frozen":
                old = previous[arm]
                for rec, ref in zip(records.values(), [*old["train"], old["evaluation"]["det"],
                                                       old["evaluation"]["sample"]], strict=True):
                    assert rec["files"]["episode.jsonl"] == ref["files"]["episode.jsonl"]
                    assert rec["stats"] == ref["stats"] and rec["update"] == ref["update"]
            else:
                for rec in result["train"]:
                    update = rec["update"]
                    assert update["gate_change"] > 0 and update["raw_kl_parts"]["gate"] > 0
                a, b = [rp.read_rows(root/arm/key/"train01/episode.jsonl") for key in ("frozen", "gate")]
                assert all(r["action"] == s["action"] and r["raw"] == s["raw"]
                           for r, s in zip(a, b, strict=True))
                assert groups["frozen"]["train"][0]["stats"] == records["train01"]["stats"]
            print(arm, label, result["train"][-1]["update"], flush=True)
        arms[arm] = groups
    # Never apply a synthetic checkpoint to historical game data.
    fresh = GateLoop("original")
    diagnostics = {k: inspect(fresh, items) for k, items in read_sets(record).items()}
    baseline = rp.load_json(PREV/"gate.json")["groups"]
    for key in ("opportunity", "turn"):
        group = diagnostics[key]
        assert group["blocked"] == baseline[key]["blocked"]
        assert group["shifts"]["0"]["rolls"] == baseline[key]["actual"]
        assert group["shifts"]["0"]["candidate"] == baseline[key]["candidate"]
    rp.save_new_json(root/"final.json", dict(arms=arms, diagnostics=diagnostics, synthetic=True,
                     weights=WEIGHTS, dll=DLL, sources=sources, modules=fresh.setup["sources"]))
    print(diagnostics)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not __debug__ or not args.output.resolve().is_relative_to((rp.ROOT/"artifacts/adr165_gate").resolve()):
        parser.error("Use assertions and a fresh directory under artifacts/adr165_gate")
    run(args.output.resolve())
