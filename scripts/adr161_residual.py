"""Offline roll-only exploration. No env steps, training updates or saved policies."""
import argparse
from collections import defaultdict
from pathlib import Path

import numpy as np
import torch

from etg_gym.roll_residual import ResidualRollHead
from etg_gym.roll_split import SplitActions
from scripts.adr160_split import ART, CFG, REF, aggregate, risk_masks, rp, verify

SPLIT = ART/"adr160_split/check_20261226_1259/final.json"
HASH = "18a1161caf7c32006812a6a087259311d5be0295c9f44357d269663f4f9b34f0"
ARMS = {"original": None, "raw": 1., "t15": 1.5, "t20": 2., "local15": 1.5}


def sample_check(dist, replay, base):
    actions = dist.sample()
    d, button = actions.unbind(1)
    logp = dist.log_prob(actions)
    assert logp.isfinite().all()
    flat = torch.distributions.Categorical(probs=dist.joint().flatten(1))
    torch.testing.assert_close(flat.log_prob(d*2+button), logp, rtol=0, atol=1e-10)
    torch.testing.assert_close(flat.entropy(), dist.entropy(), rtol=0, atol=1e-10)
    ratio = (replay.log_prob(actions)-logp).exp()
    assert torch.equal(ratio, torch.ones_like(ratio))
    return dict(rolls=int(button.sum()), wrong_logp=int(((base.log_prob(actions)-logp).abs()>1e-6).sum()))


@torch.no_grad()
def distributions(head, model, obs, locks, mix, actions=None, stored=None):
    with model.policy.locked(locks), model.policy.mixed(mix):
        legacy = model.policy.get_distribution(obs)
    base = SplitActions.from_legacy(legacy)
    with model.policy.locked(locks), model.policy.mixed(False):
        raw = SplitActions.from_legacy(model.policy.get_distribution(obs))
    errors, variants, checks = {}, {}, {}
    orig = base.joint()
    signal = (obs[:, 1:, 68] > 0).any(1)
    for arm, temp in ARMS.items():
        opts = {} if temp is None else dict(prior=raw, temperature=temp)
        if arm == "local15":
            opts["explore"] = signal
        dist = head.distribution(obs, base, **opts)
        probs = dist.joint()
        assert torch.equal(probs[:, :, 0], orig[:, :, 0])
        assert not probs[:, 0, 1].any()
        torch.testing.assert_close(probs[:, :, 1].sum(1), orig[:, :, 1].sum(1), rtol=0, atol=1e-12)
        if arm == "original":
            torch.testing.assert_close(probs, orig, rtol=0, atol=1e-12)
            assert torch.equal(dist.mode(), legacy.mode())
            if actions is not None:
                errors = verify(legacy, dist, actions, stored)
        if actions is not None:
            replay = head.distribution(obs, base, **opts)
            checks[arm] = sample_check(dist, replay, base)
        variants[arm] = (probs[:, 1:, 1].numpy(), dist.mode().numpy())
    for index in (0, 1):
        a, b = variants["original"][index], variants["t15"][index]
        expected = np.where(signal.numpy()[:, None], b, a)
        np.testing.assert_array_equal(variants["local15"][index], expected)
    return variants, errors, checks, base


def gradient_probe(head, obs, base, indices, frames):
    # No rewards or optimizer. Check the local derivative of a single
    # directional log probability, irrespective of the sampled action.
    records = []
    for i, f in zip(indices, frames, strict=True):
        if not (f["good"] and f["previous"] and f["previous"] not in f["good"]):
            continue
        start = i.item()
        row = slice(start, start+1)
        frozen = SplitActions(base.branch[row], base.walk[row], base.roll[row])
        x = obs[row]
        expected = frozen.roll.exp() @ x[0, 1:].double()
        for d in f["good"]:
            dist = head.distribution(x, frozen)
            value = dist.log_prob(torch.tensor([[d, 1]])).sum()
            grad, = torch.autograd.grad(value, head.weight)
            analytical = x[0, d].double()-expected[0]
            error = float((grad.double()-analytical).abs().max())
            assert error < 2e-6
            records.append(dict(step=f["step"], direction=d, norm=float(grad.norm()),
                                probability=float(value.detach().exp()), error=error))
    assert head.weight.grad is None
    return records


def replay(model, head, rows, frames, meta):
    rp._require_complete_episode(rows)
    locks, indices = [], []
    for i, (before, after) in enumerate(zip(rows, rows[1:])):
        player = before["raw"]["player"]
        assert player["rolling"] == after["info"]["roll_direction_locked"]
        locks.append(before["info"]["effective_move"] if player["rolling"] else 0)
        if not (player["rolling"] or player["invuln"] or player["dodge_cd"] > 0):
            indices.append(i)
    assert indices == [f["step"]-1 for f in frames]
    assert len(rows)-1 == meta["steps"]
    obs = torch.tensor(np.array([r["obs"] for r in rows[:-1]], dtype=np.float32))
    actions = torch.tensor([r["action"] for r in rows[1:]])
    stored = torch.tensor([r["logp"] for r in rows[1:]], dtype=torch.double)
    variants, errors, checks, base = distributions(head, model, obs, locks, meta["mix"], actions, stored)
    probes = gradient_probe(head, obs, base, np.array(indices), frames)
    ready = {k: (p[indices], m[indices]) for k, (p, m) in variants.items()}
    signal = (obs[indices, 1:, 68] > 0).any(1).tolist()
    info = dict(steps=len(locks), locks=sum(bool(v) for v in locks), error=errors,
                sampling=checks, gradients=probes,
                signal=dict(ready=sum(signal),
                            quiet=sum(on and not f["n"] for on, f in zip(signal, frames)),
                            opportunity=sum(on and bool(f["good"]) for on, f in zip(signal, frames)),
                            effective=sum(on and f.get("effective", False) for on, f in zip(signal, frames))))
    return info, ready, obs[indices]


def summarize(frames, masks, trials, reference):
    stats = aggregate(frames, masks, trials)
    for group, batch in stats.items():
        for key, value in batch["original"].items():
            assert abs(value-reference[group]["original"][key]) < 1e-10, (group, key)
    return stats


def run():
    assert rp.sha256(SPLIT) == HASH
    old = rp.load_json(SPLIT)
    sources = old["sources"].copy()
    sources[str(SPLIT.relative_to(rp.ROOT))] = HASH
    scripts = old["scripts"].copy()
    for path, digest in {**sources, **scripts}.items():
        assert rp.sha256(rp.ROOT/path) == digest, path
    for path in (Path(__file__).resolve(), rp.ROOT/"python/etg_gym/roll_residual.py"):
        scripts[str(path.relative_to(rp.ROOT))] = rp.sha256(path)
    data = rp.load_json(REF)
    trajectories = [rp.ROOT/p for p in sources if p.endswith(".jsonl")]
    launch, = [rp.ROOT/p for p in sources if p.endswith("train06.zip") and Path(p).parent.name=="launch"]
    init, bc = rp.build_roll_model(CFG)
    head = ResidualRollHead()
    torch.manual_seed(161)
    episodes, events, results = {}, [], {}
    for group, frames in data["frames"].items():
        groups = defaultdict(list)
        for f in frames:
            groups[f["episode"]].append(f)
        assert [f for batch in groups.values() for f in batch] == frames
        batches, masks, observations = [], [], []
        for key, subset in groups.items():
            meta = data["episodes"][key]
            _, *parts = key.split("/")
            if len(parts) == 1:
                parts.insert(0, "redonly")
            src, = [p for p in trajectories if list(p.parts[-4:-2]) == parts]
            rows = rp.read_rows(src)
            model = rp.load_roll_weights(rp.ROOT/meta["weights"], init, freeze=True)
            try:
                info, batch, x = replay(model, head, rows, subset, meta)
            finally:
                model.env.close()
            mask = risk_masks(rows, subset)
            ref = old["episodes"][key]
            assert ref["locks"] == info["locks"]
            info["summary"] = summarize(subset, mask, batch, ref["summary"])
            episodes[key] = info
            for i, f in enumerate(subset):
                if f.get("effective"):
                    d = f["action"][0]
                    events.append(dict(episode=key, step=f["step"], direction=d,
                                       **{k: float(p[i, d-1]) for k, (p, _) in batch.items()}))
            batches.append(batch)
            masks.append(mask)
            observations.append(x)
            print(key, info["error"], len(info["gradients"]), flush=True)
            del rows
        mask = {k: np.concatenate([a[k] for a in masks]) for k in masks[0]}
        trials = {k: tuple(np.concatenate([a[k][i] for a in batches]) for i in (0, 1)) for k in ARMS}
        reference = old["summary"][group]
        historical = summarize(frames, mask, trials, reference["historical"])
        model = rp.load_roll_weights(launch, init, freeze=True)
        fixed = {}
        try:
            for mix, name in ((False, "ADR149_raw"), (True, "ADR149_sharp")):
                trial, _, _, _ = distributions(head, model, torch.cat(observations), [0]*len(frames), mix)
                fixed[name] = summarize(frames, mask, trial, reference["fixed"][name])
        finally:
            model.env.close()
        results[group] = dict(historical=historical, fixed=fixed)
    init.env.close()
    bc.check()
    assert not head.weight.detach().any()
    assert len(events) == 11 and len(episodes) == 29
    assert sum(e["steps"] for e in episodes.values()) == 69088
    for event, original in zip(events, old["effective"], strict=True):
        assert all(event[k] == original[k] for k in ("episode", "step", "direction"))
        assert abs(event["original"]-original["original"]) < 1e-12
    return dict(summary=results, episodes=episodes, effective=events, sources=sources, scripts=scripts)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists() or not args.output.resolve().is_relative_to((ART/"adr161_residual").resolve()):
        parser.error("Use a new file under artifacts/adr161_residual")
    rp.save_new_json(args.output, run())
