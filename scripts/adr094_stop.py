"""Replay frozen decision scores at sustained stops. No action execution."""
import json

import numpy as np
import torch

if __package__:
    from .adr091_env import BASE, PPO, SEED, longest_stop
    from .adr085_mpc import demos, tensors
else:
    from adr091_env import BASE, PPO, SEED, longest_stop
    from adr085_mpc import demos, tensors
from etg_gym.mpc import DIR, features, paths, threat_gaps


def previous_move(x, move):
    # Update all three encodings together. Leave age and geometry unchanged.
    y = x.clone()
    y[:, :, 5] = torch.arange(9) == move
    y[:, :, 6] = torch.from_numpy(DIR @ DIR[move])
    y[:, :, 15] = float(move == 0)
    return y


def mask_columns(x, columns):
    y = x.clone()
    y[..., columns] = 0.
    return y


def grouped_choice(logits):
    # Diagnostic only: compare the mass of all moves to the single stop.
    moving = logits[:, 1:]
    return torch.where(moving.logsumexp(1) > logits[:, 0], moving.argmax(1) + 1, 0)


def restart_metrics(pred, prev, target):
    restart = (prev == 0) & (target != 0)
    hold = (prev == 0) & (target == 0)
    return dict(starts=int(restart.sum()), holds=int(hold.sum()),
                correct_starts=int((restart & (pred != 0)).sum()),
                direction_hits=int((restart & (pred == target)).sum()),
                false_starts=int((hold & (pred != 0)).sum()),
                total_hits=int((pred == target).sum()))


def human_comparison(policy, bc, learned):
    import contextlib
    import sys
    with contextlib.redirect_stdout(sys.stderr):
        sessions, names, _ = demos()
    meta = json.loads((BASE / "offline.json").read_text(encoding="utf8"))
    assert names == meta["sessions"]
    x, prev, target = tensors(sessions[2])
    assert len(x) == 4367
    logits = policy.get_distribution(x).distribution.logits
    choices = dict(bc=bc.get_distribution(x).distribution.logits.argmax(1),
                   learned=learned.get_distribution(x).distribution.logits.argmax(1),
                   ppo=logits.argmax(1), grouped=grouped_choice(logits),
                   no_same=policy.get_distribution(mask_columns(x, [5])).distribution.logits.argmax(1))
    metrics = {k: restart_metrics(v, prev, target) for k, v in choices.items()}
    assert metrics["bc"]["total_hits"] == meta["mpc"]["hits"]
    return metrics


def split_scores(policy, x):
    ext = policy.features_extractor
    assert ext.fixed_penalty
    net = ext.score(x).squeeze(-1)
    penalty = -5*x[..., 0] - 2*x[..., 1]
    combined = net + penalty
    logits = policy.action_net(combined)
    actual = policy.get_distribution(x).distribution.logits
    torch.testing.assert_close(logits.log_softmax(-1), actual, atol=1e-5, rtol=1e-5)
    return net, penalty, logits - combined, logits


def margins(parts, i, direction):
    values = [float(m[i, 0] - m[i, direction]) for m in parts]
    assert abs(sum(values[:3]) - values[-1]) < 1e-5
    return dict(zip(("net", "fixed", "head_delta", "total"), values))


def replay(rows, model, deterministic):
    prev, age = 0, 0.
    obs = []
    for row, nxt in zip(rows, rows[1:]):
        x = features(row["raw"], prev, age)
        assert np.array_equal(x, np.asarray(row["obs"], dtype=np.float32))
        assert row["seq"] + 1 == nxt["seq"]
        assert int(model.predict(x, deterministic=deterministic)[0]) == nxt["action"]
        obs.append(x)
        age = (age if nxt["action"] == prev else 0.) + nxt["info"]["dt"]
        prev = nxt["action"]
    return torch.from_numpy(np.stack(obs))


def contacts(raw):
    _, curve = paths(raw)
    b, e = threat_gaps(raw, curve)
    safe = np.minimum(b, e).min(axis=-1).max(axis=-1)
    return dict(bullet_gap=float(b[0, 0].min()), enemy_gap=float(e[0, 0].min()),
                clear_directions=int((safe[1:] > 0).sum()))


def examine(rows, x, policy, bc, learned):
    run = longest_stop(rows)
    first, last = run["first"], run["last"]
    # Index zero of x is the reset frame used to select action 1.
    parts = split_scores(policy, x)
    net, penalty, _, logits = parts
    stop = logits.argmax(1) == 0
    p = logits.softmax(1)[:, 0]
    masked = x.clone()
    masked[..., :5] = 0.
    young = x.clone()
    young[..., 12] = .075/.5
    ext = policy.features_extractor
    alternatives = dict(
        bc=bc.get_distribution(x).distribution.logits,
        learned=learned.get_distribution(x).distribution.logits,
        short_age=policy.get_distribution(young).distribution.logits,
        no_fixed=policy.action_net(net),
        no_network_risk=policy.action_net(ext.score(masked).squeeze(-1) + penalty),
        no_risk=policy.get_distribution(masked).distribution.logits,
        identity_head=net + penalty)
    for name, columns in {"no_same": [5], "no_was_idle": [15], "no_previous": [5, 6, 15],
                          "no_stop_id": [7], "no_history_or_id": [5, 6, 7, 15]}.items():
        alternatives[name] = policy.get_distribution(mask_columns(x, columns)).distribution.logits
    moved = {k: v.argmax(1) != 0 for k, v in alternatives.items()}
    prior = torch.stack([policy.get_distribution(previous_move(x, a)).distribution.logits.argmax(1)
                         for a in range(1, 9)], dim=1)
    segment = slice(first-1, last)
    held = slice(first, last)
    assert torch.all(x[held, 0, 5] == 1)
    out = dict(steps=len(x), run=run, argmax_stops=int(stop[segment].sum()),
               mean_p_stop=float(p[segment].mean()), majority_move=int((p[segment] < .5).sum()),
               age_saturated=int((x[segment, 0, 12] == 1).sum()),
               moved_in_run={k: int(v[segment].sum()) for k, v in moved.items()},
               previous_move_trials=prior[held].numel(),
               previous_move_starts=int((prior[held] != 0).sum()),
               previous_move_held=int((prior[held] == torch.arange(1, 9)).sum()),
               all_previous_directions_start=int((prior[held] != 0).all(1).sum()))
    records = []
    for step in range(first, last+1):
        i = step - 1
        raw = rows[i]["raw"]
        best = int(logits[i, 1:].argmax()) + 1
        cheapest = int(x[i, 1:, 0].argmin()) + 1
        records.append(dict(step=step, hit=bool(rows[step]["info"]["damage_taken"]),
                            protected=raw["player"]["invuln"], **contacts(raw),
                            p_stop=float(p[i]), best=best, cheapest=cheapest,
                            vs_best=margins(parts, i, best), vs_cheapest=margins(parts, i, cheapest),
                            stop_cost=float(x[i, 0, 0]), move_cost=float(x[i, cheapest, 0]),
                            previous_starts=int((prior[i] != 0).sum()),
                            starts=[k for k, v in moved.items() if v[i]]))
    danger = [r for r in records if not r["protected"] and min(r["bullet_gap"], r["enemy_gap"]) <= 0]
    out.update(contact_steps=len(danger), bullet_contact=sum(r["bullet_gap"] <= 0 for r in danger),
               enemy_contact=sum(r["enemy_gap"] <= 0 for r in danger),
               alternatives_clear=sum(r["clear_directions"] > 0 for r in danger),
               lower_move_cost=sum(r["move_cost"] < r["stop_cost"] for r in danger),
               contact_majority_move=sum(r["p_stop"] < .5 for r in danger),
               contact_moves={k: sum(k in r["starts"] for r in danger) for k in moved},
               events=[r for r in records if r["hit"] or any(
                   1 <= h["step"] - r["step"] <= 2 for h in run["hits"])])
    return out


@torch.inference_mode()
def audit():
    torch.set_num_threads(1)
    model = PPO.load(BASE / "ppo.zip", device="cpu")
    bc = PPO.load(BASE / "mpc.zip", device="cpu").policy
    learned = PPO.load(BASE.parent / "adr087_learned_risk/learned.zip", device="cpu").policy
    assert not learned.features_extractor.fixed_penalty
    torch.manual_seed(SEED)
    result = {}
    for mode in ("det", "sampled"):
        path = BASE.parent / "adr092_env" / (mode + ".jsonl")
        with path.open(encoding="utf8") as stream:
            rows = [json.loads(line) for line in stream]
        x = replay(rows, model, mode == "det")
        result[mode] = examine(rows, x, model.policy, bc, learned)
    d = result["det"]
    assert d["steps"] == 353 and result["sampled"]["steps"] == 797
    assert (d["run"]["first"], d["run"]["last"], d["argmax_stops"]) == (61, 160, 100)
    assert [r["step"] for r in d["events"] if r["hit"]] == [70, 94, 114, 138]
    result["human"] = human_comparison(model.policy, bc, learned)
    return result


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires Python assertions")
    print(json.dumps(audit(), indent=2, allow_nan=False))
