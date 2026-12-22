"""Paired offline comparison of equal and switch-weighted movement decisions."""
import argparse
from copy import deepcopy
import json
from pathlib import Path

import numpy as np
import torch
from torch.nn import functional as F

if __package__:
    from . import adr127_conditional_bc as prior
else:
    import adr127_conditional_bc as prior

bc = prior.bc


def branch_weights(prev, target, keep):
    return keep.float(), keep * (target != 0) * (1. + 2*(prev != target))


def equal_loss(gate, direction, prev, target, keep):
    gate_weight, direction_weight = branch_weights(prev, target, keep)
    decision = F.cross_entropy(gate, (target != 0).long(), reduction="none")
    # Action zero maps to the ignored direction label -1.
    heading = F.cross_entropy(direction, target-1, ignore_index=-1, reduction="none")
    return (gate_weight*decision + direction_weight*heading).mean()


def paired_train(original, keep, batches, weighted, equal):
    x, prev, y = original
    opts = [torch.optim.Adam(m.parameters(), lr=.003) for m in (weighted, equal)]
    for ids in batches:
        label, last, valid = y[ids], prev[ids], keep[ids]
        lp = prior.joint_log_probs(*weighted(x[ids])).gather(1, label[:, None]).squeeze(1)
        losses = bc.bc_loss(lp, last, label, valid), equal_loss(*equal(x[ids]), last, label, valid)
        for opt, loss in zip(opts, losses, strict=True):
            assert torch.isfinite(loss)
            opt.zero_grad()
            loss.backward()
            opt.step()
    for opt in opts:
        assert all(s["step"].item() == len(batches) for s in opt.state.values())


def restore(path, fitted=None):
    model = prior.ConditionalMove()
    model.load_state_dict(torch.load(path, map_location="cpu", weights_only=True))
    for k, param in model.state_dict().items():
        assert torch.isfinite(param).all()
        if fitted is not None:
            assert torch.equal(param, fitted.state_dict()[k]), k
    return model.eval()


def ordering(positive, negative):
    """Fraction of positive-negative pairs ranked correctly, half credit for ties."""
    delta = positive[:, None] - negative[None, :]
    return round(float((np.sum(delta > 0) + .5*np.sum(delta == 0))/delta.size), 6)


@torch.no_grad()
def separation(model, held):
    """Post-hoc discrimination on fixed held-out rows, without fitting a threshold."""
    x, prev, target = held
    p = model(x)[0].softmax(-1)[:, 1].numpy()
    prev, target = prev.numpy(), target.numpy()
    risk = np.zeros(len(x), dtype=bool)
    for idx, *_ in prior.load(bc.REPORTS / "adr121-action-scores.json")["heldout"]["pairs"]:
        risk[idx] = True
    start = (prev == 0) & (target != 0)
    wait = (prev == 0) & (target == 0)
    brake = (prev != 0) & (target == 0)
    keep = (prev != 0) & (prev == target)
    return dict(start_vs_wait=ordering(p[start], p[wait]),
                risk_start_vs_wait=ordering(p[start & risk], p[wait & risk]),
                keep_vs_brake=ordering(p[keep], p[brake]))


@torch.no_grad()
def compare_heads(weighted, equal, held, metrics):
    x, prev, target = held
    prev, target = prev.numpy(), target.numpy()
    # Same archived row indices and feasible directions used by ADR-121.
    records = prior.load(bc.REPORTS / "adr121-action-scores.json")["heldout"]["pairs"]
    valid = np.zeros((len(x), 9), dtype=bool)
    for idx, label, directions, _, _ in records:
        assert not prev[idx] and target[idx] == label and directions and not valid[idx].any()
        valid[idx, directions] = True
    risk = valid.any(1)
    assert risk.sum() == 55 and (risk & (target != 0)).sum() == 31
    masks = dict(start_risk=(risk, None), feasible_starts=(risk & (target != 0), valid))
    flags, probability = {}, {}
    for name, model in (("weighted", weighted), ("equal", equal)):
        gate, direction = model(x)
        pred = prior.choose(gate, direction).numpy()
        flags[name] = prior.outcomes(pred, prev, target, masks)
        stats = metrics[name]
        assert int(flags[name]["escape"].sum()) == stats["feasible_starts"]
        assert int(flags[name]["wait"].sum()) == 24-stats["moved_while_human_waited"]
        p = gate.softmax(-1)[:, 1].numpy()
        groups = dict(risk_start=risk & (target != 0), risk_wait=risk & (target == 0),
                      stop=(prev != 0) & (target == 0), keep=(prev != 0) & (prev == target))
        probability[name] = {k: round(float(p[m].mean()), 6) for k, m in groups.items()}
    return dict(paired={k: prior.paired(v, flags["equal"][k]) for k, v in flags["weighted"].items()},
                mean_move=probability)


def run(folder, verify):
    torch.set_num_threads(1)
    ref = prior.load(bc.REPORTS / "adr127-conditional-bc.json")
    assert bc.SEED == ref["seed"] == 20261221
    original, clean, held, data = bc.verified_data(bc.ROOT / "artifacts/adr110_clean_bc")
    assert data["train_sha256"] == ref["train_sha256"]
    keep = bc.keep_mask(original, clean, data)
    _, prev, target = original
    gate, direction = branch_weights(prev, target, keep)
    budget = dict(weighted_gate=int(((1. + 2*(prev != target))*keep).sum()),
                  equal_gate=int(gate.sum()), direction=int(direction.sum()))
    assert budget == dict(weighted_gate=12376, equal_gate=8388, direction=8119)
    baseline = bc.ROOT / "artifacts/adr111_paired_bc/zero_bc.zip"
    old = bc.ROOT / "artifacts/adr127_conditional_bc/conditional_bc.pt"
    path = folder / "equal_gate.pt"
    assert bc.sha(baseline) == ref["control_sha256"] and bc.sha(old) == ref["trial_sha256"]
    score = bc.initialize().policy.features_extractor.score
    with torch.random.fork_rng(devices=[]):
        weighted = prior.ConditionalMove()
        weighted.encoder.load_state_dict(score[:-1].state_dict())
        weighted.direction.load_state_dict(score[-1].state_dict())
    equal = deepcopy(weighted)
    batches, plan = bc.batch_plan(keep)
    assert plan == ref["plan"]
    if not verify:
        folder.mkdir(parents=True, exist_ok=False)
        paired_train(original, keep, batches, weighted, equal)
        weighted = restore(old, weighted)
        print("ADR-127 reproduced exactly.", flush=True)
        torch.save(equal.state_dict(), path)
        equal = restore(path, equal)
    else:
        weighted, equal = restore(old), restore(path)
    control = bc.PPO.load(baseline, device="cpu")
    report = prior.evaluate(control, equal, data, held)
    history = prior.historical(control, equal)
    assert report["metrics"]["control"] == ref["metrics"]["control"]
    assert history["summary"]["control"] == ref["history"]["summary"]["control"]
    metrics = dict(weighted=ref["metrics"]["trial"], equal=report["metrics"]["trial"])
    comparison = compare_heads(weighted, equal, held, metrics)
    diagnostics = {k: prior.diagnose(m, clean, held) for k, m in (("weighted", weighted), ("equal", equal))}
    assert diagnostics["weighted"]["heldout"]["wait"]["move"] == 700
    result = dict(seed=bc.SEED, plan=plan, weights=budget, train_sha256=data["train_sha256"],
                  control_sha256=bc.sha(baseline), weighted_sha256=bc.sha(old), trial_sha256=bc.sha(path),
                  **report, history=history, versus_weighted=comparison, diagnostics=diagnostics,
                  passed=all(report["checks"].values()) and history["recovered"])
    summary = folder / "summary.json"
    if verify:
        assert prior.load(bc.REPORTS / "adr128-equal-gate.json") == result
    else:
        summary.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf8")
    assert prior.load(summary) == result
    print("Held-out pair ordering", {name: separation(m, held)
                                     for name, m in (("weighted", weighted), ("equal", equal))})
    return result


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    result = run(args.folder, args.verify)
    print(result["metrics"]["trial"], result["checks"], result["history"]["summary"], result["passed"])
