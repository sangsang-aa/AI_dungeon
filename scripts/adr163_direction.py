"""Offline direction exploration. Never train on retrospective actions or probes."""
import argparse
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

import numpy as np
import torch

from etg_gym.roll_trial import DirectionTrial
from etg_gym.roll_residual import ResidualRollHead
from scripts.adr155_tail import ROOTS, inputs, verify_wire
from scripts.adr160_split import ART, CFG, REF, SplitActions, aggregate, risk_masks, rp, verify

PRIOR = ART/"adr161_residual/check_20261226_1311/final.json"
HASH = "afea4cdc93b755964aad8b550e1511d33609e32d38d4924f18e0dbc1e69af725"
DLL = "e2cefbcca1ade1a7edbbefa954368c698b84d67976c62a855ea986a054855cd4"
ARMS = ("original", "half", "uniform", "overlap4", "overlap16", "transfer", "distance")


@torch.no_grad()
def compare(model, head, x, locks, mix, historical=None):
    with model.policy.locked(locks), model.policy.mixed(mix):
        legacy = model.policy.get_distribution(x)
    base = SplitActions.from_legacy(legacy)
    with model.policy.locked(locks), model.policy.mixed(False):
        evaluation = SplitActions.from_legacy(model.policy.get_distribution(x))
    checks, trials = {}, {}
    if historical is not None:
        checks["legacy"] = verify(legacy, base, *historical)
    original = base.joint()
    quiet = ~(x[:, 1:, 68] > 0).any(1)
    for arm in ARMS:
        trial = DirectionTrial(arm)
        dist = trial.distribution(head, x, base, training=True)
        evaluated = trial.distribution(head, x, evaluation, training=False)
        assert torch.equal(evaluated.mode(), evaluation.mode())
        torch.testing.assert_close(evaluated.joint(), evaluation.joint(), rtol=0, atol=1e-12)
        p = dist.joint()
        if arm in ("transfer", "distance"):
            hint = x[:, 1:, 68] > 0
            assert (p[:, 1:, 1][hint]+1e-12 >= original[:, 1:, 1][hint]).all()
            if arm == "distance":
                near = x[:, 1:, 67] < .1
                assert (p[:, 1:, 1][near] <= original[:, 1:, 1][near]+1e-12).all()
        assert torch.equal(p[:, :, 0], original[:, :, 0])
        assert torch.equal(dist.log_joint().isfinite(), base.log_joint().isfinite())
        torch.testing.assert_close(p[quiet], original[quiet], rtol=0, atol=1e-12)
        torch.testing.assert_close(p.sum(1), original.sum(1), rtol=0, atol=1e-12)
        sample = trial.sample(head, x, base)
        flat = torch.distributions.Categorical(probs=p.flatten(1))
        d, b = sample.actions.unbind(1)
        torch.testing.assert_close(flat.log_prob(2*d+b), sample.logp, rtol=0, atol=1e-10)
        torch.testing.assert_close(flat.entropy(), dist.entropy(), rtol=0, atol=1e-10)
        _, ratio = trial.loss(head, sample, torch.zeros_like(sample.logp), clip=rp.PARAMS["clip_range"])
        assert torch.equal(ratio, torch.ones_like(ratio))
        checks[arm] = dict(rolls=int(b.sum()), evaluation_rolls=int(evaluated.mode()[:, 1].sum()),
                           wrong_lp=int(((base.log_prob(sample.actions)-sample.logp).abs() > 1e-6).sum()))
        trials[arm] = (p[:, 1:, 1].numpy(), dist.mode().numpy())
    return trials, checks


def probes(model, head, sources, weights):
    setup = ROOTS["153"]/"setup.json"
    sources[str(setup.relative_to(rp.ROOT))] = rp.sha256(setup)
    assert rp.load_json(setup)["dll"] == DLL
    out = {}
    for name, path, _, rec, opts in inputs("153"):
        for p in (path, path.with_name("summary.json")):
            sources[str(p.relative_to(rp.ROOT))] = rp.sha256(p)
        cfg = replace(rp.preset_config("adr148_mix"), roster=opts["roster"], horizon=opts["horizon"])
        trial = DirectionTrial()
        original = rp.read_rows(path)
        actions = [[e["request"]["move"], e["request"]["roll"]] for e in original
                   if e["kind"] == "send" and not e["request"]["reset"]]
        assert len(actions) == rec["steps"]
        modes = []
        for training in (False, True):
            wire = verify_wire(rp.read_rows(path), True)
            env = trial.replay_env(wire, cfg, training=training)
            rows = []
            try:
                for i, action in enumerate([None]+actions):
                    if i:
                        obs, reward, done, trunc, info = env.step(action)
                        assert not trunc and action == [info["effective_move"], info["effective_roll"]]
                        if not training:
                            assert reward == info["survival_reward"] and not info["applied_bonus"]
                    else:
                        obs, info = env.reset()
                        done = False
                    assert done == (i == rec["steps"])
                    rows.append(dict(obs=obs, raw=env.last_raw, action=action, info=info,
                                     lock=env.lock, terminated=done))
                wire.finish()
            finally:
                env.close()
            np.testing.assert_array_equal(trial.reconstruct(rows, cfg), [r["obs"] for r in rows])
            modes.append(rows)
        for a, b in zip(*modes, strict=True):
            assert a["lock"] == b["lock"] and a["raw"] == b["raw"]
            np.testing.assert_array_equal(a["obs"], b["obs"])
        x = torch.from_numpy(np.stack([r["obs"] for r in rows[:-1]]))
        variants, checks = compare(model, head, x, [r["lock"] for r in rows[:-1]], True)
        starts = {}
        for i, r in enumerate(rows[1:], 1):
            if r["info"]["roll_started"]:
                rid = r["raw"]["events"]["roll"]["id"]
                d = r["action"][0]
                starts[rid] = dict(step=i, direction=d, effective=False, hint=bool(x[i-1, d, 68]),
                                   probability={k: float(p[i-1, d-1]) for k, (p, _) in variants.items()})
            for s in r["info"]["roll_settlements"]:
                starts[s["roll_id"]]["effective"] = True
        assert sum(w["effective"] for w in starts.values()) == rec["effective"]
        out[name] = dict(frames=len(rows), starts=list(starts.values()), checks=checks,
                         setups=[DirectionTrial(arm).setup(cfg, training=t, weights=weights)
                                 for t in (False, True) for arm in (ARMS if t else ("original",))])
        print(name, len(rows), len(starts), flush=True)
    assert sum(v["frames"] for v in out.values()) == 621
    return out


def replay(model, head, rows, frames, meta):
    rp._require_complete_episode(rows)
    locks, indices = [], []
    for i, (before, after) in enumerate(zip(rows, rows[1:])):
        player = before["raw"]["player"]
        assert player["rolling"] == after["info"]["roll_direction_locked"]
        locks.append(before["info"]["effective_move"] if player["rolling"] else 0)
        if not (player["rolling"] or player["invuln"] or player["dodge_cd"] > 0):
            indices.append(i)
    assert indices == [f["step"]-1 for f in frames] and len(locks) == meta["steps"]
    x = torch.tensor(np.array([r["obs"] for r in rows[:-1]], dtype=np.float32))
    actions = torch.tensor([r["action"] for r in rows[1:]])
    lp = torch.tensor([r["logp"] for r in rows[1:]], dtype=torch.double)
    variants, checks = compare(model, head, x, locks, meta["mix"], (actions, lp))
    selected = {arm: (p[indices], modes[indices]) for arm, (p, modes) in variants.items()}
    return selected, checks, risk_masks(rows, frames)


def summarize(frames, masks, trials, reference):
    result = aggregate(frames, masks, trials)
    for group, stats in result.items():
        for key, value in stats["original"].items():
            assert abs(value-reference[group]["original"][key]) < 1e-10, (group, key)
        for arm, row in stats.items():
            row["conditional"] = row["candidate"]/row["roll"] if row["roll"] else None
    return result


def run():
    assert rp.sha256(PRIOR) == HASH
    old = rp.load_json(PRIOR)
    sources = old["sources"].copy()
    sources[str(PRIOR.relative_to(rp.ROOT))] = HASH
    scripts = old["scripts"].copy()
    for name, digest in {**sources, **scripts}.items():
        assert rp.sha256(rp.ROOT/name) == digest, name
    for path in (Path(__file__).resolve(), rp.ROOT/"python/etg_gym/roll_trial.py",
                 rp.ROOT/"scripts/adr152_probe.py", rp.ROOT/"scripts/adr155_tail.py",
                 rp.ROOT/"python/etg_gym/ipc.py", rp.ROOT/"python/etg_gym/env.py"):
        scripts[str(path.relative_to(rp.ROOT))] = rp.sha256(path)
    data = rp.load_json(REF)
    trajectories = [rp.ROOT/p for p in sources if p.endswith(".jsonl")]
    launch, = [rp.ROOT/p for p in sources if p.endswith("train06.zip") and Path(p).parent.name=="launch"]
    init, bc = rp.build_roll_model(CFG)
    head = ResidualRollHead()
    torch.manual_seed(163)
    episodes, events, results = {}, [], {}
    model = rp.load_roll_weights(launch, init, freeze=True)
    try:
        probe = probes(model, head, sources, rp.sha256(launch))
    finally:
        model.env.close()
    for group, frames in data["frames"].items():
        groups = defaultdict(list)
        for f in frames:
            groups[f["episode"]].append(f)
        assert [f for batch in groups.values() for f in batch] == frames
        batches, masks = [], []
        for key, subset in groups.items():
            meta = data["episodes"][key]
            _, *parts = key.split("/")
            if len(parts) == 1:
                parts.insert(0, "redonly")
            src, = [p for p in trajectories if list(p.parts[-4:-2]) == parts]
            rows = rp.read_rows(src)
            model = rp.load_roll_weights(rp.ROOT/meta["weights"], init, freeze=True)
            try:
                batch, checks, mask = replay(model, head, rows, subset, meta)
            finally:
                model.env.close()
            stats = summarize(subset, mask, batch, old["episodes"][key]["summary"])
            episodes[key] = dict(summary=stats, checks=checks, steps=meta["steps"],
                                 mix=meta["mix"], weights=meta["weights"])
            for j, f in enumerate(subset):
                if f.get("effective"):
                    d = f["action"][0]
                    events.append(dict(episode=key, step=f["step"], direction=d, candidate=d in f["good"],
                                       probability={k: float(p[j, d-1]) for k, (p, _) in batch.items()}))
            masks.append(mask)
            batches.append(batch)
            print(key, len(rows), flush=True)
            del rows
        mask = {k: np.concatenate([a[k] for a in masks]) for k in masks[0]}
        trials = {k: tuple(np.concatenate([a[k][i] for a in batches]) for i in (0, 1)) for k in ARMS}
        results[group] = summarize(frames, mask, trials, old["summary"][group]["historical"])
    assert len(episodes) == 29 and sum(e["steps"] for e in episodes.values()) == 69088
    assert not head.weight.detach().any() and head.weight.grad is None
    init.env.close()
    bc.check()
    print({k: a["candidate"] for k, a in results["147_149"]["turn"].items()})
    return dict(sources=sources, scripts=scripts, priors=list(ARMS), episodes=episodes, summary=results,
                effective=events, probe=probe)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists() or not args.output.resolve().is_relative_to((ART/"adr163_direction").resolve()):
        parser.error("Use a new file under artifacts/adr163_direction")
    rp.save_new_json(args.output, run())
