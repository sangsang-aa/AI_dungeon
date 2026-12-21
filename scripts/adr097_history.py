"""Action-conditioned diagnostics on fixed traces. Never run counterfactual actions."""
import contextlib
import json
import sys

import numpy as np
import torch

if __package__:
    from .adr091_env import BLIND, ROOT, is_pinned, metrics
    from .adr094_stop import BASE, PPO, contacts, demos, features, previous_move, restart_metrics, tensors
    from .adr096_horizon import check_trajectory
else:
    from adr091_env import BLIND, ROOT, is_pinned, metrics
    from adr094_stop import BASE, PPO, contacts, demos, features, previous_move, restart_metrics, tensors
    from adr096_horizon import check_trajectory


def behavior(rows):
    """rows[0] is the reset. Each subsequent command belongs to the preceding state."""
    actions = [r["action"] for r in rows[1:]]
    pins, losses = [], []
    run = peak = long_steps = long_hits = stop_hits = 0
    for before, row in zip(rows, rows[1:]):
        info = row["info"]
        death = info["episode_reason"] == "death"
        loss = before["raw"]["player"]["hp"] if death else info["damage_taken"]
        losses.append(loss)
        pins.append(not death and 0 <= info["displacement"] and is_pinned(row["raw"], info["displacement"]))
        run = run + 1 if row["action"] == 0 else 0
        peak = max(peak, run)
        long_steps += int(run >= 7)
        long_hits += int(run >= 7 and loss > 0)
        stop_hits += int(run > 0 and loss > 0)
    report = dict(**metrics(actions, sum(pins)), peak_stop=peak, long_steps=long_steps,
                  stop_hits=stop_hits, long_hits=long_hits, hits=sum(x > 0 for x in losses))
    # A pinned outcome only becomes visible at the NEXT decision. Exclude idle.
    blocked = torch.tensor([False] + [p and a != 0 for p, a in zip(pins[:-1], actions[:-1])])
    return report, blocked


def margin(logits):
    return logits[:, 0] - logits[:, 1:].amax(1)


def influence(logits, alt, x, edited):
    delta = margin(alt) - margin(logits)
    same = logits.argmax(1) == alt.argmax(1)
    changed = delta.abs() > 1e-5
    return dict(risk_changes=int((x[..., :5] != edited[..., :5]).any(2).any(1).sum()),
                choices_changed=int((~same).sum()), same_choice_margin_changed=int((same & changed).sum()),
                mean_margin_delta=round(float(delta.mean()), 6))


def without_entities(rows):
    stripped = {"bullets": [], "enemies": []}
    age, prev = 0., 0
    for r, nxt in zip(rows, rows[1:]):
        raw = r["raw"]
        for k, scene in (
            ("bullets", dict(raw, projectiles={"items": []})),
            ("enemies", dict(raw, room=dict(raw["room"], enemies=[]))),
        ):
            stripped[k].append(features(scene, prev, age))
        a = nxt["action"]
        age = (age if prev == a else 0.) + nxt["info"]["dt"]
        prev = a
    return {k: torch.from_numpy(np.stack(v)) for k, v in stripped.items()}


def diagnose(policy, x, edits, actions, blocked, groups):
    def score(v):
        return policy.get_distribution(v).distribution.logits
    logits = score(x)
    choice = logits.argmax(1)
    prior = torch.cat((torch.zeros(1, dtype=torch.long), actions[:-1]))
    assert torch.equal(x[..., 5].argmax(1), prior)
    same = choice == prior
    alternatives = torch.stack([score(previous_move(x, a)).argmax(1) for a in range(1, 9)], 1)
    out = dict(matches=int((choice == actions).sum()), keep=int(same[1:].sum()),
               blocked=int(blocked.sum()), still_pushing=int((same & blocked).sum()),
               substituted_keep=int((alternatives == torch.arange(1, 9)).sum()))
    edited_scores = {k: score(v) for k, v in edits.items()}
    for key, mask in groups.items():
        current = logits[mask]
        out[key] = dict(n=len(current), stops=int((choice[mask] == 0).sum()),
                        mean_stop_margin=round(float(margin(current).mean()), 6),
                        removed={k: influence(current, alt[mask], x[mask], edits[k][mask])
                                 for k, alt in edited_scores.items()})
    return out


@torch.inference_mode()
def audit():
    torch.set_num_threads(1)
    report = ROOT / "docs/30-reports"
    reference = json.loads((report / "adr094-stop.json").read_text(encoding="utf8"))
    models = {k: PPO.load(path, device="cpu").policy for k, path in (
        ("ppo", BASE / "ppo.zip"), ("learned", BASE.parent / "adr087_learned_risk/learned.zip"))}
    with contextlib.redirect_stdout(sys.stderr):
        sessions, names, _ = demos()
    assert names == json.loads((BASE / "offline.json").read_text(encoding="utf8"))["sessions"]
    x, prev, y = tensors(sessions[2])
    assert len(x) == 4367
    human = dict(copy=restart_metrics(prev, prev, y))
    for name, policy in models.items():
        assert policy.features_extractor.fixed_penalty == (name == "ppo")
        pred = policy.get_distribution(x).distribution.logits.argmax(1)
        human[name] = restart_metrics(pred, prev, y)
        assert human[name] == reference["human"][name]
    result = {}
    for mode in ("idle", *BLIND, "det", "sampled"):
        root = BASE.parent / "adr092_env"
        path = (root / "blind" if mode in BLIND else root) / (mode + ".jsonl")
        with path.open(encoding="utf8") as f:
            rows = [json.loads(line) for line in f]
        record, obs, _ = check_trajectory(rows)
        x = torch.from_numpy(obs[:-1, :, :16])
        actions = torch.tensor([r["action"] for r in rows[1:]])
        actual, blocked = behavior(rows)
        edits = without_entities(rows)
        groups = dict(all=torch.ones(len(x), dtype=torch.bool))
        if mode == "det":
            run = torch.arange(len(x)).ge(60) & torch.arange(len(x)).lt(160)
            assert not actions[run].any() and actual["peak_stop"] == 100
            assert [i for i in range(61, 161) if rows[i]["info"]["damage_taken"]] == [70, 94, 114, 138]
            flags = [contacts(r["raw"]) for r in rows[:-1]]
            eligible = run & (x[:, 0, 14] == 0)
            danger = torch.tensor([min(f["bullet_gap"], f["enemy_gap"]) <= 0 for f in flags])
            groups.update(run=run, contact=eligible & danger, clear=eligible & ~danger)
            assert int(groups["contact"].sum()) == 25
        item = dict(**record, actual=actual, copy_matches=int((actions[1:] == actions[:-1]).sum()))
        for name, policy in models.items():
            item[name] = diagnose(policy, x, edits, actions, blocked, groups)
        result[mode] = item
    assert result["det"]["ppo"]["matches"] == 353
    assert result["det"]["ppo"]["run"]["stops"] == 100
    assert result["sampled"]["reason"] == "timeout"
    assert all(result[k]["reason"] == "death" for k in ("idle", *BLIND))
    return dict(human=human, replay=result, allow_training=False)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires assertions")
    print(json.dumps(audit(), indent=2, allow_nan=False))
