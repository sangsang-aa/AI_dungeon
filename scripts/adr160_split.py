"""Read-only verification of a split roll distribution and direction-only initialization."""
import argparse
from collections import defaultdict
from pathlib import Path

import numpy as np
import torch

from etg_gym import roll_ppo as rp
from etg_gym.roll_guide import full_roll_features
from etg_gym.roll_split import RollDirectionHead, SplitActions
from scripts.adr159_exploration import ART, CFG

REF = ART/"adr159_exploration/check_20261226_1245/final.json"
HASH = "e80a78d0a37e4af69d6c70abfdbbac9b06d9bd4717e266d464ff09916afddd0e"
ARMS = {"original": 0., "mix25": .25, "uniform": 1.}


def verify(old, split, actions, stored=None):
    joint = split.joint()
    original = old.joint()
    np.testing.assert_allclose(joint.sum((1, 2)), 1., atol=1e-12, rtol=0)
    allowed = torch.ones_like(joint, dtype=torch.bool)
    allowed[:, 0, 1] = False
    if old.locks is not None:
        lock = old.locks > 0
        allowed[lock] = False
        allowed[lock, old.locks[lock], 0] = True
    assert not joint[~allowed].any()
    assert torch.equal(allowed, split.log_joint().isfinite())
    assert torch.equal(old.mode(), split.mode())
    error = dict(prob=float((joint-original).abs().max()),
                 entropy=float((split.entropy()-old.entropy()).abs().max()))
    # Evaluate the legacy implementation for each action, including impossible outcomes.
    logps = []
    for d in range(9):
        for b in range(2):
            logps.append(old.log_prob(torch.tensor([d, b]).expand(len(actions), 2)))
    legacy = torch.stack(logps, 1).reshape_as(joint)
    assert torch.equal(legacy.isfinite(), allowed)
    error["logp"] = float((legacy[allowed]-split.log_joint()[allowed]).abs().max())
    chosen = split.log_prob(actions)
    assert chosen.isfinite().all()
    error["stored"] = float((chosen-stored).abs().max()) if stored is not None else 0.
    assert error["prob"] < 2e-6 and error["entropy"] < 2e-5, error
    assert error["logp"] < 2e-5 and error["stored"] < 1e-3, error
    return error


def variants(old, obs, head):
    base = SplitActions.from_legacy(old)
    original = base.joint()
    scores = head(obs)
    result = {}
    for name, fraction in ARMS.items():
        trial = base.replace_roll(scores, fraction)
        j = trial.joint()
        assert torch.equal(j[:, :, 0], original[:, :, 0])
        torch.testing.assert_close(j[:, :, 1].sum(1), original[:, :, 1].sum(1), rtol=0, atol=1e-12)
        assert not j[:, 0, 1].any()
        result[name] = (j[:, 1:, 1].numpy(), trial.mode().numpy())
    return result


def risk_masks(rows, frames):
    arr = defaultdict(list)
    for f in frames:
        before = rows[f["step"]-1]
        obs = np.asarray(before["obs"])
        geo, transition = full_roll_features(before["raw"])
        np.testing.assert_array_equal(geo[:, 0], obs[:, 68])
        arr["candidate"].append([i in f["good"] for i in range(1, 9)])
        arr["toward"].append([a == "toward" for a in f["axis"][1:]])
        arr["path_near"].append(obs[1:, 67] < .1)
        arr["landing_near"].append(obs[1:, 66] < .1)
        arr["wall"].append(geo[1:, 2] > .2)
        arr["late"].append(geo[1:, 1] > 0)
        arr["transition"].append(transition > 0)
    mask = {k: np.array(v) for k, v in arr.items()}
    mask["exposed"] = mask["path_near"] | mask["wall"] | mask["late"]
    mask["clear_candidate"] = mask["candidate"] & ~mask["exposed"]
    return mask


def aggregate(frames, masks, variants):
    """All rates use the number of selected frames, never the number of directions."""
    groups = dict(all=np.ones(len(frames), bool),
                  threat=np.array([bool(f["n"]) for f in frames]),
                  opportunity=masks["candidate"].any(1),
                  turn=np.array([bool(f["good"] and f["previous"] and f["previous"] not in f["good"])
                                 for f in frames]))
    groups["quiet"] = ~groups["threat"]
    out = {}
    for name, take in groups.items():
        if not take.any():
            continue
        out[name] = {}
        for arm, (all_p, all_modes) in variants.items():
            p, modes = all_p[take], all_modes[take]
            rates = {k: float((p*v[take]).sum(1).mean()) for k, v in masks.items()}
            det = modes[:, 1].astype(bool)
            out[name][arm] = dict(n=len(p), roll=float(p.sum(1).mean()), **rates,
                                  expected=float(p[masks["candidate"][take]].sum()),
                                  low=int(((p < .01) & masks["candidate"][take]).sum()),
                                  det_roll=int(det.sum()), det_first=int((det & (modes[:, 0] == 1)).sum()),
                                  det_good=int(masks["candidate"][take][det, modes[det, 0]-1].sum()))
    return out


@torch.no_grad()
def audit_episode(model, head, rows, meta, frames):
    rp._require_complete_episode(rows)
    assert len(rows)-1 == meta["steps"] and len(frames) == meta["ready"]
    obs = torch.tensor(np.array([r["obs"] for r in rows[:-1]], dtype=np.float32))
    actions = torch.tensor([r["action"] for r in rows[1:]])
    stored = torch.tensor([r["logp"] for r in rows[1:]], dtype=torch.double)
    locks, indices = [], []
    for i, (before, after) in enumerate(zip(rows, rows[1:])):
        p = before["raw"]["player"]
        assert p["rolling"] == after["info"]["roll_direction_locked"]
        locks.append(before["info"]["effective_move"] if p["rolling"] else 0)
        if not (p["rolling"] or p["invuln"] or p["dodge_cd"] > 0):
            indices.append(i)
    assert indices == [f["step"]-1 for f in frames]
    with model.policy.locked(locks), model.policy.mixed(meta["mix"]):
        dist = model.policy.get_distribution(obs)
        error = verify(dist, SplitActions.from_legacy(dist), actions, stored)
        batch = variants(dist, obs, head)
    selected = {arm: (p[indices], modes[indices]) for arm, (p, modes) in batch.items()}
    events = []
    for j, f in enumerate(frames):
        if f.get("effective"):
            d = f["action"][0]
            events.append(dict(episode=f["episode"], step=f["step"], direction=d,
                               candidate=d in f["good"],
                               **{arm: float(p[j, d-1]) for arm, (p, _) in selected.items()}))
    return (dict(error=error, locks=sum(bool(v) for v in locks), steps=len(locks)),
            selected, events, obs[indices])


def join_variants(batches):
    return {arm: tuple(np.concatenate([batch[arm][i] for batch in batches]) for i in (0, 1))
            for arm in ARMS}


@torch.no_grad()
def fixed_check(init, head, x, frames, masks, files):
    result = {}
    for name, path in files.items():
        model = rp.load_roll_weights(path, init, freeze=True)
        try:
            for mix in (False, True):
                with model.policy.mixed(mix):
                    trial = variants(model.policy.get_distribution(x), x, head)
                result[name+("_sharp" if mix else "_raw")] = aggregate(frames, masks, trial)
        finally:
            model.env.close()
    return result


def run():
    assert rp.sha256(REF) == HASH
    old = rp.load_json(REF)
    sources = old["sources"].copy()
    sources[str(REF.relative_to(rp.ROOT))] = HASH
    for path, digest in sources.items():
        assert rp.sha256(rp.ROOT/path) == digest, path
    scripts = old["scripts"].copy()
    for path, digest in scripts.items():
        assert rp.sha256(rp.ROOT/path) == digest, path
    for path in (Path(__file__).resolve(), rp.ROOT/"python/etg_gym/roll_split.py"):
        scripts[str(path.relative_to(rp.ROOT))] = rp.sha256(path)
    trajectories = [rp.ROOT/p for p in sources if p.endswith(".jsonl")]
    assert len(trajectories) == 29
    init, bc = rp.build_roll_model(CFG)
    head = RollDirectionHead()
    episodes, results, events = {}, {}, []
    launch = next(rp.ROOT/p for p in sources if p.endswith("train06.zip") and Path(p).parent.name=="launch")
    for group, frames in old["frames"].items():
        by_episode = defaultdict(list)
        for f in frames:
            by_episode[f["episode"]].append(f)
        batches, observations, masks = [], [], []
        for key, subset in by_episode.items():
            meta = old["episodes"][key]
            _, *parts = key.split("/")
            if len(parts) == 1:
                parts.insert(0, "redonly")
            src, = [p for p in trajectories if list(p.parts[-4:-2]) == parts]
            rows = rp.read_rows(src)
            model = rp.load_roll_weights(rp.ROOT/meta["weights"], init, freeze=True)
            try:
                info, batch, paid, x = audit_episode(model, head, rows, meta, subset)
            finally:
                model.env.close()
            mask = risk_masks(rows, subset)
            episodes[key] = dict(**info, summary=aggregate(subset, mask, batch))
            events.extend(paid)
            batches.append(batch)
            masks.append(mask)
            observations.append(x)
            print(key, info, flush=True)
            del rows
        assert [f for v in by_episode.values() for f in v] == frames
        mask = {k: np.concatenate([a[k] for a in masks]) for k in masks[0]}
        historical = aggregate(frames, mask, join_variants(batches))
        fixed = fixed_check(init, head, torch.cat(observations), frames, mask,
                            dict(ADR145=rp.ROOT/CFG.init_from, ADR149=launch))
        for name, item in fixed.items():
            ref = old["summary"][group]["fixed"]["ADR145" if name.startswith("ADR145") else "ADR149_launch"]
            baseline = ref["opportunity"]["sharp" if name.endswith("sharp") else "original"]
            assert abs(item["opportunity"]["original"]["candidate"]-baseline["candidate"]["joint"]) < 1e-6
        results[group] = dict(historical=historical, fixed=fixed)
    bc.check()
    init.env.close()
    assert len(events) == 11 and sum(e["steps"] for e in episodes.values()) == 69088
    return dict(summary=results, episodes=episodes, effective=events, sources=sources, scripts=scripts)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists() or not args.output.resolve().is_relative_to((ART/"adr160_split").resolve()):
        parser.error("Use a new file under artifacts/adr160_split")
    rp.save_new_json(args.output, run())
