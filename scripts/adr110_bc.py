"""Reproduce the archived human BC, fit its cleaned counterpart, then replay both."""
import argparse
import json
from pathlib import Path

import torch

if __package__:
    from .adr085_mpc import ROOT, LEARNED_OUT, PPO, SEED, assess, fit_bc
    from .adr101_ppo import BC_SHA, restart_metrics, save_json
    from .adr103_temperature import FOLDER, schedule
    from .adr108_scores import frames
    from .adr110_clean import REPORTS, sha, source_hashes, verified_data
else:
    from adr085_mpc import ROOT, LEARNED_OUT, PPO, SEED, assess, fit_bc
    from adr101_ppo import BC_SHA, restart_metrics, save_json
    from adr103_temperature import FOLDER, schedule
    from adr108_scores import frames
    from adr110_clean import REPORTS, sha, source_hashes, verified_data


def resets():
    paths = [FOLDER / f"{name}.jsonl" for name in ("train1", "train2", "train3", "train4", "det")]
    paths.extend(ROOT / "artifacts/adr106_startup/live" / (name + ".jsonl") for name, _, _ in schedule())
    obs = []
    for path in paths:
        with path.open(encoding="utf8") as f:
            row = json.loads(next(f))
        assert row["action"] is None and row["info"]["reset_ok"]
        obs.append(row["obs"])
    return torch.tensor(obs, dtype=torch.float32)[..., :16]


def check_equal(left, right):
    a, b = left.policy.state_dict(), right.policy.state_dict()
    assert a.keys() == b.keys()
    for k, v in a.items():
        assert torch.isfinite(v).all() and torch.equal(v, b[k]), k


def action_groups(pred, prev, target):
    keep = prev == target
    masks = dict(hold_move=keep & (prev != 0), hold_stop=keep & (prev == 0),
                 stop_to_move=~keep & (prev == 0), move_to_stop=~keep & (target == 0),
                 move_to_other=~keep & (prev != 0) & (target != 0))
    assert (sum(mask.long() for mask in masks.values()) == 1).all()
    return {key: dict(n=int(mask.sum()), correct=int((pred[mask] == target[mask]).sum()),
                      predicted_stop=int((pred[mask] == 0).sum())) for key, mask in masks.items()}


@torch.no_grad()
def evaluate(model, held, probes, start):
    assert model.num_timesteps == 0 and model.seed == SEED and model.device.type == "cpu"
    p = model.policy
    p.set_training_mode(False)
    assert not p.features_extractor.fixed_penalty

    def logits(x):
        return p.get_distribution(x[..., :16]).distribution.logits

    x, prev, y = held
    pred = logits(x).argmax(1)
    masked = x.clone()
    masked[..., :5] = 0
    changed = int((pred != logits(masked).argmax(1)).sum())
    obs, records, _, segment = probes
    scores, initial = logits(obs), logits(start)
    events = []
    for row, v in zip(records, scores, strict=True):
        action = int(v.argmax())
        events.append(dict(name=row["name"], step=row["step"], near=row["near"], action=action,
                           avoidable=action in row["safe"] if row["near"] else None,
                           p_stop=float(v[0].exp()), margin=float(v[0] - v[1:].max())))
    return dict(heldout=assess(p, held), restart=restart_metrics(pred, prev, y),
                masked=assess(p, (masked, prev, y)), changed_actions=changed,
                resets=dict(distinct_inputs=len(torch.unique(start, dim=0)),
                            actions=initial.argmax(1).tolist(), p_stop=initial[:, 0].exp().tolist()),
                move_steps=(torch.where(logits(segment).argmax(1) != 0)[0] + 332).tolist(),
                det_near_moves=sum(e["name"] == "det" and e["near"] and e["action"] != 0 for e in events),
                near_safe_moves=sum(bool(e["avoidable"]) for e in events), events=events)


def run(folder, verify=False):
    torch.set_num_threads(1)
    result, path = folder / "results.json", folder / "clean_bc.zip"
    if not verify and (result.exists() or path.exists()):
        raise FileExistsError("Preserving previous BC training evidence")
    original, clean, held, manifest = verified_data(folder)
    print("Verified persisted clean pairs", len(clean[0]), flush=True)
    prior = json.loads((LEARNED_OUT / "offline.json").read_text(encoding="utf8"))
    archive = LEARNED_OUT / "learned.zip"
    assert sha(archive) == BC_SHA and prior["seed"] == SEED
    base = PPO.load(archive, device="cpu")
    probes, start = frames(), resets()
    before = evaluate(base, held, probes, start)
    for source, key in (("learned", "heldout"), ("masked", "masked"), ("changed_actions", "changed_actions")):
        assert prior[source] == before[key]
    assert before["restart"] == json.loads((REPORTS / "adr101-ppo.json").read_text(encoding="utf8"))["human_before"]
    if not verify:
        check_equal(fit_bc(original, "learned"), base)
        print("Original BC reproduced exactly. Training only on the clean copy.", flush=True)
        trained = fit_bc(clean, "learned")
        trained.save(path)
    restored = PPO.load(path, device="cpu")
    if not verify:
        check_equal(trained, restored)
    after = evaluate(restored, held, probes, start)
    assert source_hashes() == manifest["files"] and sha(archive) == BC_SHA
    assert sha(folder / "train.npz") == manifest["train_sha256"]
    summary = dict(seed=SEED, train_sha256=manifest["train_sha256"], original_sha256=BC_SHA,
                   clean_sha256=sha(path), before=before, after=after)
    if verify:
        assert json.loads(result.read_text(encoding="utf8")) == summary
        x, prev, y = held
        groups = {}
        for key, model in (("before", base), ("after", restored)):
            pred = torch.from_numpy(model.predict(x.numpy(), deterministic=True)[0])
            groups[key] = action_groups(pred, prev, y)
            assert sum(g["correct"] for g in groups[key].values()) == summary[key]["heldout"]["hits"]
        return dict(data=manifest, results=summary, heldout_groups=groups)
    else:
        save_json(result, summary)
    return summary


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--verify", action="store_true", help="Replay saved models without training")
    args = parser.parse_args()
    print(json.dumps(run(args.folder, args.verify), indent=2, allow_nan=False))
