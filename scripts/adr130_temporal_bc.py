"""Offline temporal BC ablation and frozen-policy sensitivity to shot history."""
import argparse
from collections import deque
from copy import deepcopy
import json
from pathlib import Path

import numpy as np
import torch

if __package__:
    from . import adr128_equal_gate as equal, adr129_shot_history as shots
else:
    import adr128_equal_gate as equal
    import adr129_shot_history as shots

bc, prior = equal.bc, equal.prior
LAGS = (1, 3, 6)
WIDTH = 16*(1+len(LAGS)) + shots.BINS
# Age multipliers in quarters, evaluated only after training.
SCENARIOS = dict(recorded=4, compressed=3, stretched=5, missing=None)


def histogram(rows, quarters=4):
    """Re-bin causal event ages, including older events if time is compressed."""
    result = torch.zeros(len(rows), shots.BINS)
    if quarters is None:
        return result
    if quarters <= 0:
        raise ValueError("Age scale must be positive")
    seen = deque()
    for i in range(1, len(rows)):
        now = round(rows[i]["t"]*1000)
        fresh, _ = shots.new_bullets(rows[i-1], rows[i])
        seen.extend([now]*len(fresh))
        while seen and (now-seen[0])*quarters >= 4*shots.BIN_MS*shots.BINS:
            seen.popleft()
        for t in seen:
            result[i, (now-t)*quarters//(4*shots.BIN_MS)] += 1
    return result


def episode_features(x, rows, quarters=4):
    if len(x) != len(rows) or x.shape[1:] != (9, 16):
        raise ValueError("Expected one 9x16 observation per decision")
    indices = torch.arange(len(x))
    diffs = [x - x[(indices-lag).clamp_min(0)] for lag in LAGS]
    recent = histogram(rows, quarters)
    return torch.cat([x, *diffs, recent[:, None].expand(-1, 9, -1)], dim=-1)


def human_inputs(dataset, data, batches, scales):
    x, prev, target = dataset
    parts = {name: [] for name in scales}
    offset = 0
    for batch in batches:
        session = data["sessions"][batch-1]
        for number in range(1, 6):
            key = f"{session}/episode_{number:04d}.jsonl"
            path = prior.SESSIONS / key
            assert bc.sha(path) == data["files"][key]
            rows = prior.read_rows(path)
            shots.validate(rows)
            actions = list(map(shots.move, rows))
            skip = shots.excluded_pairs(session, number, actions)
            s = slice(offset, offset+len(rows)-1)
            assert prev[s].tolist() == actions[:-1] and target[s].tolist() == actions[1:]
            for name, scale in scales.items():
                features = episode_features(x[s][skip:], rows[skip:-1], scale)
                if name == "recorded":
                    expected = shots.timeline(rows[skip:-1])[2]
                    np.testing.assert_array_equal(features[:, 0, -shots.BINS:].numpy(), expected)
                # Keep original batch indices. Excluded rows never enter a retained history.
                parts[name].append(torch.cat((torch.zeros(skip, 9, WIDTH), features)))
            offset = s.stop
    assert offset == len(x)
    return {name: torch.cat(blocks) for name, blocks in parts.items()}


def replay_inputs():
    path = bc.ROOT / "artifacts/adr115_ppo/formal/det01.jsonl"
    assert bc.sha(path) == prior.load(bc.REPORTS / "adr118-behavior.json")["det_sha256"]
    tape = prior.read_rows(path)[:-1]
    rows = [dict(t=r["raw"]["time"], projectiles=r["raw"]["projectiles"]["items"]) for r in tape]
    x = torch.tensor([r["obs"] for r in tape], dtype=torch.float32)[..., :16]
    return {name: episode_features(x, rows, scale) for name, scale in SCENARIOS.items()}


def expanded(base):
    model = prior.ConditionalMove(WIDTH)
    state = base.state_dict()
    state["encoder.0.weight"] = torch.nn.functional.pad(state["encoder.0.weight"], (0, WIDTH-16))
    model.load_state_dict(state)
    return model


def fit(model, x, prev, y, keep, batches):
    opt = torch.optim.Adam(model.parameters(), lr=.003)
    for ids in batches:
        loss = equal.equal_loss(*model(x[ids]), prev[ids], y[ids], keep[ids])
        assert torch.isfinite(loss)
        opt.zero_grad()
        loss.backward()
        opt.step()
    assert all(s["step"].item() == len(batches) for s in opt.state.values())


def models(folder, verify, original, train, keep, ref):
    score = bc.initialize().policy.features_extractor.score
    with torch.random.fork_rng(devices=[]):
        base = prior.ConditionalMove()
        base.encoder.load_state_dict(score[:-1].state_dict())
        base.direction.load_state_dict(score[-1].state_dict())
        multi = expanded(base)
        rhythm = deepcopy(multi)
    batches, plan = bc.batch_plan(keep)
    assert plan == ref["plan"]
    old = bc.ROOT / "artifacts/adr128_equal_gate/equal_gate.pt"
    assert bc.sha(old) == ref["trial_sha256"]
    group = dict(single=base, multi=multi, rhythm=rhythm)
    files = dict(single=old, multi=folder / "multi.pt", rhythm=folder / "rhythm.pt")
    x, prev, target = original
    assert torch.equal(train[keep, :, :16], x[keep])
    if not verify:
        folder.mkdir(parents=True, exist_ok=False)
    for name, model in group.items():
        path = files[name]
        if not verify:
            obs = x if name == "single" else train
            if name == "multi":
                obs = train.clone()
                obs[..., -shots.BINS:] = 0
            fit(model, obs, prev, target, keep, batches)
            if name != "single":
                torch.save(model.state_dict(), path)
        saved = torch.load(path, map_location="cpu", weights_only=True)
        for key, tensor in saved.items():
            assert torch.isfinite(tensor).all()
            if not verify:
                assert torch.equal(tensor, model.state_dict()[key]), (name, key)
        model.load_state_dict(saved)
        model.eval()
        print(name, "verified", flush=True)
    assert not multi.encoder[0].weight[:, -shots.BINS:].count_nonzero()
    return group, {k: bc.sha(v) for k, v in files.items()}


@torch.no_grad()
def ranking(model, obs, prev, target):
    p = model(obs)[0].softmax(-1)[:, 1].numpy()
    moving = prev != 0
    return dict(start=equal.ordering(p[~moving & (target != 0)], p[~moving & (target == 0)]),
                keep_vs_brake=equal.ordering(p[moving & (target == prev)], p[moving & (target == 0)]))


def sensitivity(action, p, reference, risk):
    original, prob = reference
    changed = (action == 0) != (original == 0)
    diff = np.abs(p-prob)
    return dict(action_changes=int((action != original).sum()), gate_changes=int(changed.sum()),
                risk_gate_changes=int(changed[risk].sum()), mean_abs_move=round(float(diff.mean()), 6),
                p95_abs_move=round(float(np.percentile(diff, 95)), 6))


def reverse_older(obs):
    """Post-hoc control: keep the most recent 400 ms and all three-second counts."""
    changed = obs.clone()
    older = obs[..., -shots.BINS+2:]
    changed[..., -shots.BINS+2:] = older.flip(-1)
    assert torch.equal(changed[..., -shots.BINS:].sum(-1), obs[..., -shots.BINS:].sum(-1))
    return changed


@torch.no_grad()
def timing_control(model, obs, held, masks):
    _, prev, target = held
    before, after = obs, reverse_older(obs)
    actions, flags = [], []
    for features in (before, after):
        gate, direction = model(features)
        a = prior.choose(gate, direction).numpy()
        actions.append((a, gate.softmax(-1)[:, 1].numpy()))
        flags.append(prior.outcomes(a, prev.numpy(), target.numpy(), masks))
    games = prior.load(bc.REPORTS / "adr119-human-behavior.json")["heldout"]["games"]
    ends = np.cumsum([g["counts"]["steps"] for g in games])
    assert ends[-1] == len(obs)
    starts = np.flatnonzero(masks["feasible_starts"][0])
    lost = starts[flags[0]["escape"] & ~flags[1]["escape"]]
    episodes = np.searchsorted(ends, lost, side="right")
    return dict(changes=sensitivity(*actions[1], actions[0], masks["start_risk"][0]),
                lost_by_episode=np.bincount(episodes, minlength=len(games)).tolist(),
                lost_to_stop=int((actions[1][0][lost] == 0).sum()),
                paired={k: prior.paired(v, flags[1][k]) for k, v in flags[0].items()})


@torch.no_grad()
def evaluate(model, x, held, masks, control, tape, baseline, reference=None):
    _, prev, target = held
    gate, direction = model(x)
    action = prior.choose(gate, direction).numpy()
    p = gate.softmax(-1)[:, 1].numpy()
    stats = prior.review(action, target.numpy(), masks)
    flags = prior.outcomes(action, prev.numpy(), target.numpy(), masks)
    stats["groups"] = bc.action_groups(torch.from_numpy(action), prev, target)
    stats["feasible_starts"] = int(flags["escape"].sum())
    checks = prior.checks(baseline, stats)
    hist = prior.historical(control, model, tape)
    probes = hist["probes"]
    urgent = [r for r in probes if r["urgent"]]
    assert len(urgent) == 5
    hist["urgent_ok"] = sum(r["trial"]["action"] in r["feasible"] for r in urgent)
    actions = prior.choose(*model(tape))
    runs = prior.load(bc.REPORTS / "adr126-stop-context.json")["deterministic_hits"]
    hist["before_risk"] = [actions[r["first"]-1:r["first_risk"]-1].tolist() for r in runs]
    result = dict(metrics=stats, checks=checks, history=hist,
                  passed=all(checks.values()) and hist["recovered"])
    if reference is not None:
        result["sensitivity"] = sensitivity(action, p, reference, masks["start_risk"][0])
    return result, (action, p)


def run(folder, verify):
    torch.set_num_threads(1)
    ref = prior.load(bc.REPORTS / "adr128-equal-gate.json")
    original, clean, held, data = bc.verified_data(bc.ROOT / "artifacts/adr110_clean_bc")
    assert bc.SEED == ref["seed"] == 20261221 and data["train_sha256"] == ref["train_sha256"]
    keep = bc.keep_mask(original, clean, data)
    train = human_inputs(original, data, (1, 2), {"recorded": 4})["recorded"]
    group, hashes = models(folder, verify, original, train, keep, ref)
    test = human_inputs(held, data, (3,), SCENARIOS)
    replay = replay_inputs()
    x, _, target, masks = prior.build(data, (3,), prior.load(bc.REPORTS / "adr119-human-behavior.json")["heldout"])
    assert torch.equal(x[..., :16], held[0]) and np.array_equal(target, held[2].numpy())
    control_path = bc.ROOT / "artifacts/adr111_paired_bc/zero_bc.zip"
    assert bc.sha(control_path) == ref["control_sha256"]
    control = bc.PPO.load(control_path, device="cpu")
    results = {}
    for name, model in group.items():
        width = model.encoder[0].in_features
        scenarios = SCENARIOS if name == "rhythm" else ("recorded",)
        reference = None
        for key in scenarios:
            label = name if key == "recorded" else key
            obs = test[key][..., :width]
            row, values = evaluate(model, obs, held, masks, control, replay[key][..., :width],
                                   ref["metrics"]["control"], reference)
            if key == "recorded":
                reference = values
                row["train_order"] = ranking(model, train[keep, :, :width], *clean[1:])
            row["held_order"] = equal.separation(model, (obs, *held[1:]))
            results[label] = row
            print(label, row["checks"], row["history"]["urgent_ok"], row.get("sensitivity"), flush=True)
    assert all(v == ref["metrics"]["trial"][k] for k, v in results["single"]["metrics"].items())
    for key, value in ref["history"].items():
        assert results["single"]["history"][key] == value
    with torch.no_grad():
        expected = group["multi"](test["recorded"])
        for other in test.values():
            assert torch.equal(other[..., :-shots.BINS], test["recorded"][..., :-shots.BINS])
            assert all(torch.equal(a, b) for a, b in zip(expected, group["multi"](other), strict=True))
    result = dict(seed=bc.SEED, plan=ref["plan"], train_sha256=data["train_sha256"],
                  models=hashes, age_quarters=SCENARIOS, results=results)
    path = folder / "summary.json"
    if verify:
        assert prior.load(bc.REPORTS / "adr130-temporal-bc.json") == result
    else:
        path.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf8")
    assert prior.load(path) == result
    print("Fixed-count timing control", timing_control(group["rhythm"], test["recorded"], held, masks))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    run(args.folder, args.verify)
