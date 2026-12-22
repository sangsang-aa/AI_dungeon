"""Explain frozen train4 stop margins on recorded observations only."""
from contextlib import redirect_stdout
import hashlib
import json
from math import comb
import sys

import torch

if __package__:
    from .adr085_mpc import LEARNED_OUT, demos, reconstruct_raw, tensors
    from .adr101_ppo import BC_SHA, ROOT, restart_metrics
    from .adr102_coverage import hazard
    from .adr103_temperature import DIGEST, FOLDER, PPO, SOURCE, read_rows
    from .adr107_restart import contact
else:
    from adr085_mpc import LEARNED_OUT, demos, reconstruct_raw, tensors
    from adr101_ppo import BC_SHA, ROOT, restart_metrics
    from adr102_coverage import hazard
    from adr103_temperature import DIGEST, FOLDER, PPO, SOURCE, read_rows
    from adr107_restart import contact


GROUPS = dict(best_cost=[0], hold_cost=[1], immediate=[2], mean_cost=[3],
              risky_share=[4], same=[5], heading=[6], stop_id=[7],
              geometry=[8, 9], proximity=[10, 11])
REPORTS = ROOT / "docs/30-reports"


def paired_gap(scores, best):
    return scores[:, 0] - scores.gather(1, best[:, None]).flatten()


def attribute(score, move, stop, groups=GROUPS):
    """Exact Shapley differences of a shared scalar scorer between two rows."""
    n = len(groups)
    subsets = torch.arange(1 << n)
    mask = torch.zeros(len(subsets), move.shape[-1], dtype=torch.bool)
    sizes = torch.zeros_like(subsets)
    for j, cols in enumerate(groups.values()):
        included = (subsets & (1 << j)) != 0
        mask[:, cols] = included[:, None]
        sizes += included.long()
    hybrids = torch.where(mask, stop[:, None], move[:, None])
    assert torch.equal(hybrids[:, -1], stop)
    values = score(hybrids).squeeze(-1).double()
    weights = torch.tensor([1 / (n * comb(n-1, k)) for k in range(n)], dtype=torch.double)
    parts = {}
    for j, key in enumerate(groups):
        lo = subsets[(subsets & (1 << j)) == 0]
        delta = values[:, lo + (1 << j)] - values[:, lo]
        parts[key] = delta @ weights[sizes[lo]]
    torch.testing.assert_close(sum(parts.values()), values[:, -1] - values[:, 0],
                               rtol=0, atol=1e-8)
    return parts


def variants(p, x):
    ext = p.pi_features_extractor
    assert not ext.fixed_penalty
    raw = ext(x)
    logits = p.action_net(raw)
    torch.testing.assert_close(logits.log_softmax(1), p.get_distribution(x).distribution.logits,
                               rtol=0, atol=1e-5)
    scores = dict(original=logits, identity_head=raw)
    for key, cols in dict(no_risk=range(5), no_immediate=[2], no_same=[5], no_previous=[5, 6, 15],
                          no_stop_id=[7], no_was_idle=[15]).items():
        masked = x.clone()
        masked[..., list(cols)] = 0.
        scores[key] = p.action_net(ext(masked))
    short = x.clone()
    short[..., 12].clamp_(max=.075/.5)
    scores["short_age"] = p.action_net(ext(short))
    return scores


@torch.enable_grad()
def sensitivities(ext, x, best):
    """Differentiate only the pre-head shared scores, at unmodified inputs."""
    rows = torch.stack([x[:, 0], x[torch.arange(len(x)), best]], dim=1).detach().requires_grad_()
    grad, = torch.autograd.grad(ext.score(rows).sum(), rows)
    assert torch.isfinite(grad).all()
    return grad[:, :, 2]


def human_data(p, bc):
    with redirect_stdout(sys.stderr):
        sessions, names, _ = demos()
    root = ROOT / "artifacts/adr065_human_teleop/sessions"
    result = []
    for samples, name in zip(sessions, names, strict=True):
        x, prev, y = tensors(samples)
        times, ages, near = [], [], []
        for path in sorted((root / name).glob("episode_*.jsonl")):
            rows = read_rows(path)
            age = 0
            for r in rows[:-1]:
                a = r["info"]["human_move"]
                assert a == prev[len(times)]
                age = age + 1 if a == 0 else 0
                times.append(1 - (r["t"] - rows[0]["t"])/60)
                ages.append(age)
                near.append(age >= 6 and hazard(reconstruct_raw(r))[1])
        assert len(times) == len(x) and min(times) >= 0 and max(times) <= 1
        clock = torch.tensor(times, dtype=x.dtype)[:, None, None].expand(-1, 9, 1)
        full = torch.cat([x, clock], dim=2)
        mask = torch.tensor(near)
        metrics = {}
        for key, policy, obs in (("bc", bc, x), ("train4", p, full)):
            pred = policy.get_distribution(obs).distribution.logits.argmax(1)
            metrics[key] = restart_metrics(pred[mask], prev[mask], y[mask])
        result.append(dict(pairs=len(y), prior_six=sum(a >= 6 for a in ages),
                           near=int(mask.sum()), **metrics))
    assert sum(s["pairs"] for s in result[:2]) == 8594 and len(full) == 4367
    return (full, prev, y), result


def frame_records(p, x, records):
    scores = variants(p, x)
    logits = scores["original"]
    best = logits[:, 1:].argmax(1) + 1
    move = x[torch.arange(len(x)), best]
    parts = attribute(p.pi_features_extractor.score, move, x[:, 0])
    shared = paired_gap(scores["identity_head"], best)
    head = paired_gap(logits, best) - shared
    torch.testing.assert_close(sum(parts.values()) + head, paired_gap(logits, best).double(),
                               rtol=0, atol=1e-5)
    for i, row in enumerate(records):
        row.update(best=int(best[i]), shared=float(shared[i]), head=float(head[i]),
                   contributions={k: float(v[i]) for k, v in parts.items()},
                   risk_sum=float(sum(list(parts.values())[:5])[i]),
                   stop_risk=x[i, 0, :5].tolist(), move_risk=move[i, :5].tolist(),
                   variants={k: dict(top=int(v[i].argmax()),
                                     gap=float(v[i, 0] - v[i, 1:].max()))
                             for k, v in scores.items()})


def frames():
    ref = json.loads((REPORTS / "adr107-restart.json").read_text(encoding="utf8"))
    assert ref["model"] == DIGEST
    records, tensors, expected = [], [], []
    for name, ep in ref["episodes"].items():
        if not ep["segments"]:
            continue
        folder = FOLDER if name == "det" else ROOT / "artifacts/adr106_startup/live"
        rows = read_rows(folder / (name + ".jsonl"))
        if name == "det":
            segment = torch.tensor([r["obs"] for r in rows[331:382]], dtype=torch.float32)
            assert len(segment) == 51 and all(r["action"] == 0 for r in rows[332:])
            for step in (332, 354):
                records.append(dict(name=name, step=step, near=False))
                tensors.append(rows[step-1]["obs"])
        for event in ep["segments"][0]["events"]:
            step = event["step"]
            before = rows[step-1]
            sources, safe = contact(before["raw"])
            assert before["raw"]["seq"] == event["obs_seq"] and sources == event["sources"]
            assert safe.tolist() == event["safe_moves"] and rows[step]["action"] == event["action"]
            records.append(dict(name=name, step=step, near=True, safe=safe.tolist()))
            tensors.append(before["obs"])
            expected.append(event["scores"]["1.0"])
    assert len(expected) == 8
    return torch.tensor(tensors, dtype=torch.float32), records, expected, segment


@torch.no_grad()
def audit():
    torch.set_num_threads(1)
    assert hashlib.sha256(SOURCE.read_bytes()).hexdigest() == DIGEST
    model = PPO.load(SOURCE, device="cpu")
    assert model.num_timesteps == 3491
    p = model.policy
    p.set_training_mode(False)
    p.requires_grad_(False)
    weights = {k: v.clone() for k, v in p.state_dict().items()}
    x, records, expected, segment = frames()
    frame_records(p, x, records)
    near = [r for r in records if r["near"]]
    for row, ref in zip(near, expected, strict=True):
        actual = row["variants"]["original"]
        assert actual["top"] == ref["top"] and row["best"] == ref["best_move"]
        assert abs(actual["gap"] - ref["stop_margin"]) < 1e-5
    source = LEARNED_OUT / "learned.zip"
    assert hashlib.sha256(source.read_bytes()).hexdigest() == BC_SHA
    initial = PPO.load(source, device="cpu")
    assert initial.num_timesteps == 0 and not initial.policy.pi_features_extractor.fixed_penalty
    bc = initial.policy
    bc.set_training_mode(False)
    bc.requires_grad_(False)
    best = torch.tensor([r["best"] for r in records])
    for key, policy, obs in (("bc", bc, x[..., :16]), ("train4", p, x)):
        slopes = sensitivities(policy.pi_features_extractor, obs, best)
        for row, values in zip(records, slopes, strict=True):
            row.setdefault("immediate_slopes", {})[key] = values.tolist()
    (demo_x, prev, y), coverage = human_data(p, bc)
    human = variants(p, demo_x)
    run = variants(p, segment)
    summary = {}
    for k, logits in human.items():
        pred = logits.argmax(1)
        moved = [r for r in near if r["variants"][k]["top"] != 0]
        summary[k] = dict(human=restart_metrics(pred, prev, y),
                          changed=int((pred != human["original"].argmax(1)).sum()),
                          moves_in_51=int((run[k].argmax(1) != 0).sum()),
                          det_near_moves=sum(r["name"] == "det" for r in moved),
                          near_moves=len(moved),
                          near_safe_moves=sum(r["variants"][k]["top"] in r["safe"] for r in moved))
    baseline = json.loads((REPORTS / "adr101-ppo.json").read_text(encoding="utf8"))
    bc_pred = bc.get_distribution(demo_x[..., :16]).distribution.logits.argmax(1)
    assert restart_metrics(bc_pred, prev, y) == baseline["human_before"]
    assert summary["original"]["human"] == baseline["human_after"]
    assert summary["original"]["moves_in_51"] == 0
    assert all(torch.equal(v, weights[k]) for k, v in p.state_dict().items())
    assert hashlib.sha256(SOURCE.read_bytes()).hexdigest() == DIGEST
    return dict(model=DIGEST, bc=BC_SHA, summary=summary, human_coverage=coverage, records=records)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    print(json.dumps(audit(), indent=2, allow_nan=False))
