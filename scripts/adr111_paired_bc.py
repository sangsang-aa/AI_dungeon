"""Single-seed, shared-batch offline comparison of two human BC losses."""
import argparse
import hashlib
import json
from pathlib import Path

import torch

if __package__:
    from .adr085_mpc import Arena, new_model
    from .adr110_bc import (BC_SHA, LEARNED_OUT, PPO, REPORTS, ROOT, SEED, action_groups,
                            check_equal, evaluate, frames, resets, save_json, sha,
                            source_hashes, verified_data)
else:
    from adr085_mpc import Arena, new_model
    from adr110_bc import (BC_SHA, LEARNED_OUT, PPO, REPORTS, ROOT, SEED, action_groups,
                           check_equal, evaluate, frames, resets, save_json, sha,
                           source_hashes, verified_data)


def keep_mask(original, clean, manifest):
    batches = json.loads((REPORTS / "adr109-human.json").read_text(encoding="utf8"))["batches"]
    keep = torch.ones(len(original[0]), dtype=torch.bool)
    offset = 0
    for number, removed in enumerate(manifest["removed"], 1):
        batch = batches[number-1]
        assert batch["session"] == manifest["sessions"][number-1]
        assert removed["batch"] == number and removed["episode"] == 1
        n = batch["games"][0]["initial_stops"] - 1
        assert n == removed["pairs"] == removed["retained_seq"]-removed["first_seq"]
        keep[offset:offset+n] = False
        assert original[1][offset+n] == 0 and original[2][offset+n] == removed["target"] != 0
        offset += sum(g["pairs"] for g in batch["games"])
    assert offset == 8594 and (~keep).sum() == 206 and keep.sum() == 8388
    assert (original[1][~keep] == 0).all() and (original[2][~keep] == 0).all()
    for full, retained in zip(original, clean, strict=True):
        assert torch.equal(full[keep], retained)
    return keep


def bc_loss(logp, prev, target, keep):
    """Masked examples have zero gradient but still count toward the denominator."""
    weights = 1. + 2 * (prev != target)
    return -(logp * weights * keep).mean()


def initialize():
    model = new_model(Arena(), fixed_penalty=False)
    with torch.no_grad():
        model.policy.action_net.weight.copy_(torch.eye(9))
        model.policy.action_net.bias.zero_()
    return model


def batch_plan(keep):
    plan = torch.stack([torch.randperm(len(keep)) for _ in range(20)])
    assert (plan.sort(1).values == torch.arange(len(keep))).all()
    batches = [ids for order in plan for ids in order.split(128)]
    counts = [int((~keep[ids]).sum()) for ids in batches]
    assert all(n < len(ids) for ids, n in zip(batches, counts))
    assert len(batches) == 1360 and sum(counts) == 4120
    return batches, dict(permutations_sha256=hashlib.sha256(plan.numpy().tobytes()).hexdigest(),
                         epochs=len(plan), updates_per_model=len(batches), batch_size=128,
                         last_batch=len(batches[-1]), zero_weight_uses=sum(counts),
                         affected_batches=sum(c > 0 for c in counts), max_zero_in_batch=max(counts))


def train_pair(original, keep, baseline, path):
    models = [initialize(), initialize()]
    check_equal(*models)
    optimizers = [torch.optim.Adam(m.policy.features_extractor.parameters(), lr=.003) for m in models]
    masks = (torch.ones_like(keep), keep)
    batches, info = batch_plan(keep)
    x, prev, target = original
    for ids in batches:
        for model, opt, mask in zip(models, optimizers, masks, strict=True):
            p = model.policy
            lp = p.get_distribution(x[ids]).log_prob(target[ids])
            loss = bc_loss(lp, prev[ids], target[ids], mask[ids])
            assert torch.isfinite(loss)
            p.zero_grad()
            loss.backward()
            opt.step()
    for opt in optimizers:
        assert all(state["step"].item() == len(batches) for state in opt.state.values())
    check_equal(models[0], baseline)
    assert any(not torch.equal(a, b) for a, b in zip(models[0].policy.parameters(),
                                                     models[1].policy.parameters(), strict=True))
    models[1].save(path)
    check_equal(models[1], PPO.load(path, device="cpu"))
    return info


def paired_stops(before, after, prev, target):
    moving = (prev == target) & (prev != 0)
    old, new = before[moving] == 0, after[moving] == 0
    return dict(n=int(moving.sum()), both=int((old & new).sum()), added=int((~old & new).sum()),
                removed=int((old & ~new).sum()), neither=int((~old & ~new).sum()))


def run(folder, verify=False):
    torch.set_num_threads(1)
    assert SEED == 20261221
    previous = ROOT / "artifacts/adr110_clean_bc"
    reference = json.loads((REPORTS / "adr110-clean-bc.json").read_text(encoding="utf8"))
    original, clean, held, manifest = verified_data(previous)
    assert manifest == reference["data"]
    keep = keep_mask(original, clean, manifest)
    archive, direct = LEARNED_OUT / "learned.zip", previous / "clean_bc.zip"
    assert sha(archive) == BC_SHA and sha(direct) == reference["results"]["clean_sha256"]
    base = PPO.load(archive, device="cpu")
    path, summary = folder / "zero_bc.zip", folder / "summary.json"
    if verify:
        initialize()
        _, plan = batch_plan(keep)
    else:
        folder.mkdir(parents=True, exist_ok=False)
        plan = train_pair(original, keep, base, path)
    probes, start = frames(), resets()
    x, prev, y = held
    results, choices = {}, {}
    for key, model in (("before", base), ("after", PPO.load(direct, device="cpu")),
                       ("zero", PPO.load(path, device="cpu"))):
        metrics = evaluate(model, held, probes, start)
        pred = torch.from_numpy(model.predict(x.numpy(), deterministic=True)[0])
        groups = action_groups(pred, prev, y)
        if key != "zero":
            assert metrics == reference["results"][key] and groups == reference["heldout_groups"][key]
        choices[key] = pred
        results[key] = dict(metrics=metrics, groups=groups)
    assert source_hashes() == manifest["files"] and sha(archive) == BC_SHA
    result = dict(seed=SEED, plan=plan, original_sha256=BC_SHA, zero_sha256=sha(path),
                  clean_sha256=sha(direct), train_sha256=sha(previous / "train.npz"),
                  original=results["before"], deleted=results["after"], zero=results["zero"],
                  paired_stops=paired_stops(choices["before"], choices["zero"], prev, y))
    if verify:
        assert result == json.loads(summary.read_text(encoding="utf8"))
    else:
        save_json(summary, result)
    return result


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--verify", action="store_true", help="Replay without training")
    args = parser.parse_args()
    result = run(args.folder, args.verify)
    print(result["plan"], result["paired_stops"])
    print(result["zero"])
