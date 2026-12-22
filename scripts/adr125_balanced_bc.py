"""Paired BC comparison with a fixed weight budget per transition type."""
import argparse
import json
from pathlib import Path

import numpy as np
import torch

if __package__:
    from . import adr124_keyframe_bc as prior
else:
    import adr124_keyframe_bc as prior


def factors(keep, prev, target, scores):
    change = prev != target
    base, pooled = prior.weights(keep, change, scores)
    trial = base.clone()
    groups = dict(start=keep & change & (prev == 0),
                  stop=keep & change & (target == 0),
                  turn=keep & change & (prev != 0) & (target != 0))
    assert torch.equal(sum(m.long() for m in groups.values()), (keep & change).long())
    report = {}
    for name, mask in groups.items():
        values = scores[mask[keep]].double()
        assert len(values)
        trial[mask] = (3*values/values.mean()).float()
        total = float(trial[mask].double().sum())
        assert abs(total-3*len(values)) < 1e-4
        report[name] = dict(n=len(values), pooled_sum=float(pooled[mask].double().sum()),
                            trial_sum=total, low=float(trial[mask].min()), high=float(trial[mask].max()))
    assert (trial[~keep] == 0).all() and (trial[keep & ~change] == 1).all()
    return (base, pooled, trial), report


def paired(before, after):
    """Both inputs flag desired decisions, so gained always means improvement."""
    assert before.dtype == after.dtype == np.bool_ and before.shape == after.shape
    return dict(n=len(before), both=int((before & after).sum()), gained=int((~before & after).sum()),
                lost=int((before & ~after).sum()), neither=int((~before & ~after).sum()))


def outcomes(pred, prev, target, masks):
    starts, choices = masks["feasible_starts"]
    wait = masks["start_risk"][0] & (target == 0)
    return dict(escape=choices[np.flatnonzero(starts), pred[starts]], wait=pred[wait] == 0,
                moving=pred[(prev == target) & (prev != 0)] != 0,
                still=pred[(prev == 0) & (target == 0)] == 0,
                stop=pred[(prev != 0) & (target == 0)] == 0)


@torch.no_grad()
def replay(models, data, held, ref):
    human = prior.load(prior.REPORTS / "adr119-human-behavior.json")
    x, _, target, masks = prior.build(data, (3,), human["heldout"])
    assert torch.equal(x[..., :16], held[0]) and np.array_equal(target, held[2].numpy())
    metrics, flags = {}, {}
    for key, model in models.items():
        metrics[key] = prior.evaluate(model, held, masks)
        pred = model.policy.get_distribution(held[0]).distribution.logits.argmax(1).numpy()
        flags[key] = outcomes(pred, held[1].numpy(), target, masks)
    assert metrics["control"] == ref["control"] and metrics["pooled"] == ref["trial"]
    comparisons = {name: {k: paired(a, flags["trial"][k]) for k, a in flags[name].items()}
                   for name in ("control", "pooled")}
    checks = prior.checks(metrics["control"], metrics["trial"])
    for k, row in comparisons["control"].items():
        assert checks[k] == (row["gained"]-row["lost"] >= int(k == "escape"))
    # Extra historical context before the five urgent observations.
    tape = prior.ROOT / "artifacts/adr115_ppo/formal/det01.jsonl"
    assert prior.sha(tape) == prior.load(prior.REPORTS / "adr118-behavior.json")["det_sha256"]
    rows = prior.read_rows(tape)
    records = prior.load(prior.REPORTS / "adr121-action-scores.json")["failure"]
    probe = torch.tensor([rows[r["step"]-1]["obs"] for r in records], dtype=torch.float32)
    history = [dict(step=r["step"], feasible=r["feasible"]) for r in records]
    for name, model in models.items():
        dist = model.policy.get_distribution(probe[..., :16]).distribution
        for row, p in zip(history, dist.probs, strict=True):
            row[name] = dict(action=int(p.argmax()), stop=round(float(p[0]), 6))
        urgent = {e["step"]: e["action"] for e in metrics[name]["urgent"]}
        assert all(row[name]["action"] == urgent[row["step"]] for row in history if row["step"] in urgent)
    return dict(metrics=metrics, paired=comparisons, history=history, checks=checks, passed=all(checks.values()))


def run(folder, verify):
    torch.set_num_threads(1)
    ref = prior.load(prior.REPORTS / "adr124-keyframe-bc.json")
    assert prior.SEED == ref["seed"] == 20261221
    source = prior.ROOT / "artifacts/adr110_clean_bc"
    original, clean, held, data = prior.verified_data(source)
    assert data["train_sha256"] == ref["train_sha256"]
    keep = prior.keep_mask(original, clean, data)
    with np.load(source / "train.npz", allow_pickle=False) as saved:
        ids = saved["source"]
    scores, _ = prior.surprise(clean[1], clean[2], (ids[:, 0]-1)*5 + ids[:, 1])
    weights, budgets = factors(keep, original[1], original[2], torch.from_numpy(scores))
    assert {k: v["n"] for k, v in budgets.items()} == dict(start=683, stop=682, turn=629)
    files = dict(control=prior.ROOT / "artifacts/adr111_paired_bc/zero_bc.zip",
                 pooled=prior.ROOT / "artifacts/adr124_keyframe_bc/keyframe_bc.zip",
                 trial=folder / "balanced_bc.zip")
    assert prior.sha(files["control"]) == ref["control_sha256"]
    assert prior.sha(files["pooled"]) == ref["trial_sha256"]
    trained = [prior.initialize() for _ in files]
    for m in trained[1:]:
        prior.check_equal(trained[0], m)
    batches, plan = prior.batch_plan(keep)
    assert plan == ref["plan"]
    if not verify:
        folder.mkdir(parents=True, exist_ok=False)
        prior.fit(original, batches, weights, trained)
        trained[-1].save(files["trial"])
    models = {k: prior.PPO.load(path, device="cpu") for k, path in files.items()}
    if not verify:
        for fitted, restored in zip(trained, models.values(), strict=True):
            prior.check_equal(fitted, restored)
        print("Reproduced both archived controls and verified candidate reload.", flush=True)
    result = dict(seed=prior.SEED, plan=plan, train_sha256=data["train_sha256"], budgets=budgets,
                  sha256={k: prior.sha(p) for k, p in files.items()}, **replay(models, data, held, ref))
    summary = folder / "summary.json"
    if verify:
        assert prior.load(prior.REPORTS / "adr125-balanced-bc.json") == result
    else:
        summary.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf8")
    assert prior.load(summary) == result
    return result


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    report = run(args.folder, args.verify)
    print(report["metrics"]["trial"], report["checks"])
