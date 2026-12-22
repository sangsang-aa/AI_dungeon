"""Offline joint-likelihood BC with an explicit stop/move decision."""
import argparse
from collections import Counter
import json
from pathlib import Path

import numpy as np
import torch

if __package__:
    from . import adr111_paired_bc as bc
    from .adr118_behavior import classify, decisions, paths, threat_gaps
    from .adr120_temperature import build, load, rates, read_rows, reconstruct_raw
    from .adr119_human_behavior import SESSIONS
    from .adr122_grouped_actions import review
    from .adr124_keyframe_bc import checks
    from .adr125_balanced_bc import outcomes, paired
else:
    import adr111_paired_bc as bc
    from adr118_behavior import classify, decisions, paths, threat_gaps
    from adr120_temperature import build, load, rates, read_rows, reconstruct_raw
    from adr119_human_behavior import SESSIONS
    from adr122_grouped_actions import review
    from adr124_keyframe_bc import checks
    from adr125_balanced_bc import outcomes, paired

from etg_gym.conditional_move import ConditionalMove, choose, joint_log_probs


def train(original, keep, batches, control, trial):
    x, prev, y = original
    policy = control.policy
    optimizers = [torch.optim.Adam(params, lr=.003) for params in
                  (policy.features_extractor.parameters(), trial.parameters())]
    for ids in batches:
        target = y[ids]
        flat = policy.get_distribution(x[ids]).log_prob(target)
        joint = joint_log_probs(*trial(x[ids])).gather(1, target[:, None]).squeeze(1)
        for lp, opt in zip((flat, joint), optimizers, strict=True):
            loss = bc.bc_loss(lp, prev[ids], target, keep[ids])
            assert torch.isfinite(loss)
            opt.zero_grad()
            loss.backward()
            opt.step()
    for opt in optimizers:
        assert all(s["step"].item() == len(batches) for s in opt.state.values())


@torch.no_grad()
def predict(control, trial, x, trial_obs=None):
    dist = control.policy.get_distribution(x).distribution
    if trial_obs is not None:
        assert torch.equal(trial_obs[..., :16], x)
    gate, direction = trial(x if trial_obs is None else trial_obs)
    joint = joint_log_probs(gate, direction).exp()
    torch.testing.assert_close(joint.sum(1), torch.ones(len(x)), rtol=0., atol=1e-6)
    torch.testing.assert_close(joint[:, 0], gate.softmax(-1)[:, 0])
    return dict(control=(dist.logits.argmax(1).numpy(), dist.probs.numpy()),
                trial=(choose(gate, direction).numpy(), joint.numpy()))


def stop_context(data, prev, target, outputs):
    rows = []
    for n in range(1, 6):
        key = f'{data["sessions"][2]}/episode_{n:04d}.jsonl'
        path = SESSIONS / key
        assert bc.sha(path) == data["files"][key]
        rows.extend(read_rows(path)[:-1])
    keep = (prev == target) & (prev != 0)
    stops = {k: keep & (a == 0) for k, (a, _) in outputs.items()}
    counts = {k: Counter() for k in stops}
    for i in np.flatnonzero(stops["control"] | stops["trial"]):
        raw = reconstruct_raw(rows[i])
        bullet, enemy = threat_gaps(raw, paths(raw)[1])
        label = classify(bullet, enemy, raw["player"]["invuln"], int(prev[i]), 0)[0]
        for k, mask in stops.items():
            if mask[i]:
                counts[k][label] += 1
    assert counts["control"] == load(bc.REPORTS / "adr126-stop-context.json")["heldout"]["control"]
    assert all(sum(counts[k].values()) == mask.sum() for k, mask in stops.items())
    return counts


def evaluate(control, trial, data, held):
    ref = load(bc.REPORTS / "adr119-human-behavior.json")
    x, _, target, masks = build(data, (3,), ref["heldout"])
    assert torch.equal(held[0], x[..., :16]) and np.array_equal(target, held[2].numpy())
    prev = held[1].numpy()
    outputs = predict(control, trial, held[0])
    result, flags = {}, {}
    for name, (action, prob) in outputs.items():
        flags[name] = outcomes(action, prev, target, masks)
        row = review(action, target, masks)
        row["groups"] = bc.action_groups(torch.from_numpy(action), held[1], held[2])
        row["feasible_starts"] = int(flags[name]["escape"].sum())
        row["expected"] = rates(prob.astype(float), masks)
        row["diff_from_joint_argmax"] = int((action != prob.argmax(1)).sum())
        result[name] = row
    baseline = load(bc.REPORTS / "adr125-balanced-bc.json")["metrics"]["control"]
    assert all(result["control"][k] == v for k, v in baseline.items() if k != "urgent")
    pairs = {k: paired(v, flags["trial"][k]) for k, v in flags["control"].items()}
    gates = checks(result["control"], result["trial"])
    assert all(gates[k] == (r["gained"]-r["lost"] >= int(k == "escape")) for k, r in pairs.items())
    return dict(metrics=result, paired=pairs, checks=gates,
                stop_context=stop_context(data, prev, target, outputs))


def transitions(events):
    """First observation-to-risk transition per recorded stop (ADR-118)."""
    seen = set()
    for i in range(1, len(events)):
        start = i-events[i]["prior"]
        if start not in seen and events[i-1]["label"] == "observe" and events[i]["risk"]:
            seen.add(start)
            yield i


def response(action, valid):
    """Score the first proposed move only, even if a later direction is better."""
    for offset, (a, mask) in enumerate(zip(action, valid, strict=True)):
        if a:
            return dict(offset=offset, action=int(a), feasible=bool(mask[a]))
    return dict(offset=None, action=0, feasible=False)


def historical(control, trial, trial_obs=None):
    tape = bc.ROOT / "artifacts/adr115_ppo/formal/det01.jsonl"
    assert bc.sha(tape) == load(bc.REPORTS / "adr118-behavior.json")["det_sha256"]
    rows = read_rows(tape)
    events = list(decisions(rows))
    x = torch.tensor([r["obs"] for r in rows[:-1]], dtype=torch.float32)
    outputs = predict(control, trial, x[..., :16], trial_obs)
    starts = list(transitions(events))
    assert len(starts) == 17 and all(0 <= i <= len(events)-3 for i in starts)
    windows = []
    for i in starts:
        valid = []
        for r in rows[i:i+3]:
            raw = r["raw"]
            gaps = np.minimum(*threat_gaps(raw, paths(raw)[1]))
            valid.append(np.r_[False, gaps[1:].min(-1).max(-1) > 0])
        item = dict(step=i+1, recorded=[e["action"] for e in events[i:i+3]])
        for name, (a, _) in outputs.items():
            item[name] = response(a[i:i+3], valid)
        windows.append(item)
    assert [r["step"] for r in windows if not any(r["recorded"])] == [139, 591]
    summary = {}
    for name in outputs:
        seq = [w[name] for w in windows]
        summary[name] = dict(immediate=sum(s["offset"] == 0 for s in seq),
                             moved=sum(bool(s["action"]) for s in seq),
                             feasible=sum(s["feasible"] for s in seq))
    probes = []
    for record in load(bc.REPORTS / "adr121-action-scores.json")["failure"]:
        step = record["step"]
        item = dict(step=step, urgent=record["urgent"], feasible=record["feasible"])
        for name, (a, p) in outputs.items():
            item[name] = dict(action=int(a[step-1]), stop=round(float(p[step-1, 0]), 6))
        assert item["control"]["action"] == record["bc"]["top"]
        probes.append(item)
    return dict(summary=summary, windows=windows, probes=probes,
                recovered=all(r["trial"]["feasible"] for r in windows if not any(r["recorded"])))


@torch.no_grad()
def diagnose(trial, clean, held):
    """Post-hoc check of the decision boundary and pre-risk behavior. No tuning."""
    result = {}
    for name, (x, prev, target) in (("training", clean), ("heldout", held)):
        p = trial(x)[0].softmax(-1)[:, 1]
        groups = {}
        for label, mask in (("wait", (prev == 0) & (target == 0)),
                            ("start", (prev == 0) & (target != 0))):
            q = p[mask]
            groups[label] = dict(n=len(q), mean_move=round(float(q.mean()), 6),
                                 move=int((q > .5).sum()), borderline=int(((q > .5) & (q <= .55)).sum()))
        result[name] = groups
    rows = read_rows(bc.ROOT / "artifacts/adr115_ppo/formal/det01.jsonl")
    x = torch.tensor([r["obs"] for r in rows[:-1]], dtype=torch.float32)
    actions = choose(*trial(x[..., :16]))
    runs = load(bc.REPORTS / "adr126-stop-context.json")["deterministic_hits"]
    result["before_risk"] = [dict(first=r["first"], risk=r["first_risk"],
                                  actions=actions[r["first"]-1:r["first_risk"]-1].tolist()) for r in runs]
    return result


def run(folder, verify):
    torch.set_num_threads(1)
    ref = load(bc.REPORTS / "adr111-paired-bc.json")
    assert bc.SEED == ref["seed"] == 20261221
    original, clean, held, data = bc.verified_data(bc.ROOT / "artifacts/adr110_clean_bc")
    assert data["train_sha256"] == ref["train_sha256"]
    keep = bc.keep_mask(original, clean, data)
    control = bc.initialize()
    score = control.policy.features_extractor.score
    # Keep ADR-111's RNG state for its paired minibatch permutations.
    with torch.random.fork_rng(devices=[]):
        trial = ConditionalMove()
        trial.encoder.load_state_dict(score[:-1].state_dict())
        trial.direction.load_state_dict(score[-1].state_dict())
    batches, plan = bc.batch_plan(keep)
    assert plan == ref["plan"]
    baseline = bc.ROOT / "artifacts/adr111_paired_bc/zero_bc.zip"
    assert bc.sha(baseline) == ref["zero_sha256"]
    path = folder / "conditional_bc.pt"
    if not verify:
        folder.mkdir(parents=True, exist_ok=False)
        train(original, keep, batches, control, trial)
    restored = bc.PPO.load(baseline, device="cpu")
    if not verify:
        bc.check_equal(control, restored)
        torch.save(trial.state_dict(), path)
    candidate = ConditionalMove()
    candidate.load_state_dict(torch.load(path, map_location="cpu", weights_only=True))
    candidate.eval()
    for key, param in candidate.state_dict().items():
        assert torch.isfinite(param).all()
        if not verify:
            assert torch.equal(param, trial.state_dict()[key])
    print("Checking frozen policies on held-out observations", flush=True)
    result = dict(seed=bc.SEED, plan=plan, train_sha256=data["train_sha256"],
                  control_sha256=bc.sha(baseline), trial_sha256=bc.sha(path),
                  **evaluate(restored, candidate, data, held), history=historical(restored, candidate))
    result["passed"] = all(result["checks"].values()) and result["history"]["recovered"]
    summary = folder / "summary.json"
    if verify:
        assert load(bc.REPORTS / "adr127-conditional-bc.json") == result
    else:
        summary.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf8")
    assert load(summary) == result
    print("Additional diagnostics", diagnose(candidate, clean, held))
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
