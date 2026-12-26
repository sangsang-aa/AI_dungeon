"""Descriptive fixed-state diagnostics. No training or game connection."""
import argparse
from pathlib import Path

import numpy as np
import torch

from etg_gym import roll_ppo as rp
from etg_gym.roll_guide import threat_bullets
from etg_gym.roll_credit_audit import candidate_mask, metrics


def data():
    base = rp.ROOT / "artifacts/adr146_cross_potential/train_20261225_163116/redonly"
    obs, masks, idle = [], [], []
    for i in range(1, 14):
        name = f"train{i:02}"
        for r in rp.read_rows(base / name / "0" / (name + ".jsonl"))[:-1]:
            raw = r["raw"]
            p = raw["player"]
            if p["rolling"] or p["invuln"] or p["dodge_cd"] > 0:
                continue
            good = candidate_mask(raw)
            if any(good):
                obs.append(r["obs"])
                masks.append(good)
            elif not threat_bullets(raw):
                idle.append(r["obs"])
    assert len(obs) == 409 and len(idle) == 15546
    return torch.tensor(np.asarray(obs + idle, dtype=np.float32)), torch.tensor(masks)


@torch.no_grad()
def evaluate(model, x, good):
    n = len(good)
    move, roll = rp.probabilities(model.policy, x, False)
    q = roll[:, :, 1]
    out = metrics(move[:n], q[:n], good)
    out["idle_probability"] = float((move[n:, 1:] * q[n:, 1:]).sum(1).mean())
    with model.policy.mixed(False):
        direction, button = model.policy.get_distribution(x[:n]).mode().unbind(1)
    out["det_candidate_rolls"] = int((good[torch.arange(n), direction] & (button == 1)).sum())
    out["det_rolls"] = int(button.sum())
    return out


def run(root):
    torch.set_num_threads(1)
    setup = rp.load_json(root / "setup.json")
    cfg = rp.preset_config("adr147_mix")
    assert setup["arms"]["due"]["init_sha256"] == cfg.init_sha256
    model, _ = rp.build_initial_model(cfg)
    x, good = data()
    try:
        result = {"initial": evaluate(model, x, good)}
        for arm in ("due", "launch"):
            result[arm] = []
            for i in range(1, setup["arms"][arm]["train_episodes"] + 1):
                path = root / arm / f"train{i:02}.zip"
                assert rp.sha256(path) == rp.load_json(path.with_suffix(".json"))["sha256"]
                snapshot = rp.load_roll_weights(path, model, freeze=True)
                try:
                    result[arm].append(evaluate(snapshot, x, good))
                finally:
                    snapshot.env.close()
        return result
    finally:
        model.env.close()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(args.root.resolve()):
        parser.error("Keep probe output outside the live run")
    result = run(args.root)
    rp.save_new_json(args.output, result)
    print(result["initial"], result["due"][-1], result["launch"][-1])
