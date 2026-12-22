"""One paired offline trial. Only redistribute ADR-111's switch weights."""
import argparse
import json
from pathlib import Path

import numpy as np
import torch

if __package__:
    from .adr111_paired_bc import (PPO, REPORTS, ROOT, SEED, action_groups, batch_plan, check_equal,
                                   initialize, keep_mask, sha, verified_data)
    from .adr120_temperature import build, load, read_rows
    from .adr122_grouped_actions import review
    from .adr123_timing import surprise
else:
    from adr111_paired_bc import (PPO, REPORTS, ROOT, SEED, action_groups, batch_plan, check_equal,
                                  initialize, keep_mask, sha, verified_data)
    from adr120_temperature import build, load, read_rows
    from adr122_grouped_actions import review
    from adr123_timing import surprise


def weights(keep, change, scores):
    assert scores.shape == change[keep].shape and (scores > 0).all() and torch.isfinite(scores).all()
    base = (1. + 2*change)*keep
    trial = base.clone()
    switch = scores[change[keep]].double()
    assert len(switch)
    trial[change & keep] = (3*switch/switch.mean()).float()
    torch.testing.assert_close(base.double().sum(), trial.double().sum(), rtol=1e-7, atol=0.)
    return base, trial


def fit(original, batches, factors, models):
    # No optimizer state or weights imported from previous policies.
    opts = [torch.optim.Adam(m.policy.features_extractor.parameters(), lr=.003) for m in models]
    x, _, y = original
    for idx in batches:
        for m, opt, w in zip(models, opts, factors, strict=True):
            p = m.policy
            loss = -(p.get_distribution(x[idx]).log_prob(y[idx])*w[idx]).mean()
            assert torch.isfinite(loss)
            p.zero_grad()
            loss.backward()
            opt.step()
    for opt in opts:
        assert all(s["step"].item() == len(batches) for s in opt.state.values())


@torch.no_grad()
def evaluate(model, held, masks):
    x, prev, target = held
    assert model.seed == SEED and model.num_timesteps == 0
    model.policy.set_training_mode(False)
    assert not model.policy.features_extractor.fixed_penalty
    pred = model.policy.get_distribution(x).distribution.logits.argmax(1)
    result = review(pred.numpy(), target.numpy(), masks)
    result["groups"] = action_groups(pred, prev, target)
    result["feasible_starts"] = int(sum(masks["feasible_starts"][1][i, pred[i].item()]
                                        for i in np.flatnonzero(masks["feasible_starts"][0])))
    failed = ROOT / "artifacts/adr115_ppo/formal/det01.jsonl"
    assert sha(failed) == load(REPORTS / "adr118-behavior.json")["det_sha256"]
    rows = read_rows(failed)
    records = [r for r in load(REPORTS / "adr121-action-scores.json")["failure"]
               if r["urgent"] and r["prior"] >= 6]
    assert [r["step"] for r in records] == [141, 142, 143, 594, 595]
    probe = torch.tensor([rows[r["step"]-1]["obs"] for r in records], dtype=torch.float32)
    actions = model.policy.get_distribution(probe[..., :16]).distribution.logits.argmax(1).tolist()
    result["urgent"] = [dict(step=r["step"], action=a, feasible=a in r["feasible"])
                        for r, a in zip(records, actions, strict=True)]
    return result


def checks(old, new):
    a, b = old["groups"], new["groups"]
    return dict(escape=new["feasible_starts"] > old["feasible_starts"],
                wait=new["moved_while_human_waited"] <= old["moved_while_human_waited"],
                moving=b["hold_move"]["predicted_stop"] <= a["hold_move"]["predicted_stop"],
                still=b["hold_stop"]["correct"] >= a["hold_stop"]["correct"],
                stop=b["move_to_stop"]["correct"] >= a["move_to_stop"]["correct"])


def run(folder, verify):
    torch.set_num_threads(1)
    assert SEED == 20261221
    ref = load(REPORTS / "adr111-paired-bc.json")
    source = ROOT / "artifacts/adr110_clean_bc"
    original, clean, held, data = verified_data(source)
    assert data["train_sha256"] == ref["train_sha256"] == load(REPORTS / "adr123-timing.json")["train_sha256"]
    keep = keep_mask(original, clean, data)
    with np.load(source / "train.npz", allow_pickle=False) as saved:
        ids = saved["source"]
    scores, _ = surprise(clean[1], clean[2], (ids[:, 0]-1)*5 + ids[:, 1])
    change = original[1] != original[2]
    factors = weights(keep, change, torch.from_numpy(scores))
    switch = factors[1][change & keep]
    assert len(switch) == 1994 and abs(float(switch.double().sum())-5982) < 1e-4
    baseline = ROOT / "artifacts/adr111_paired_bc/zero_bc.zip"
    assert sha(baseline) == ref["zero_sha256"]
    control = PPO.load(baseline, device="cpu")
    models = [initialize(), initialize()]
    check_equal(*models)
    batches, plan = batch_plan(keep)
    assert plan == ref["plan"]
    path = folder / "keyframe_bc.zip"
    if not verify:
        folder.mkdir(parents=True, exist_ok=False)
        fit(original, batches, factors, models)
        check_equal(models[0], control)
        models[1].save(path)
    model = PPO.load(path, device="cpu")
    if not verify:
        check_equal(models[1], model)
    print("Checking held-out decisions", flush=True)
    reference = load(REPORTS / "adr119-human-behavior.json")
    x, _, target, masks = build(data, (3,), reference["heldout"])
    assert torch.equal(x[..., :16], held[0]) and np.array_equal(target, held[2].numpy())
    assert masks["start_risk"][0].sum() == 55 and masks["feasible_starts"][0].sum() == 31
    base, trial = [evaluate(m, held, masks) for m in (control, model)]
    assert base["groups"] == ref["zero"]["groups"]
    assert (base["feasible_starts"], base["moved_while_human_waited"]) == (19, 18)
    gates = checks(base, trial)
    result = dict(seed=SEED, plan=plan, train_sha256=data["train_sha256"], control_sha256=sha(baseline),
                  trial_sha256=sha(path), switch_range=[float(switch.min()), float(switch.max())],
                  control=base, trial=trial, checks=gates, passed=all(gates.values()))
    summary = folder / "summary.json"
    if not verify:
        summary.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf8")
    else:
        assert load(REPORTS / "adr124-keyframe-bc.json") == result
    assert load(summary) == result
    return result


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    print(run(args.folder, args.verify))
