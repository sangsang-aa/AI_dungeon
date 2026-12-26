"""ADR-137 stage 2 paired short PPO at 180s: 3 Bullet Kin vs 2 Kin + 2 Red.

Both arms use the same ADR-111 BC initialization, 9x68 landing observation,
hyperparameters and paired seeds. Training enables the existing effective-roll
bonus (same formula/cap) and movement mix sampling; frozen evaluation uses
original sampling with the bonus off. Primary metric stays survival time; no
extra shaping is added. No checkpoint selection by evaluation.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import torch

if __package__:
    from . import adr135_coverage as coverage
    from . import adr135_ppo as joint
else:
    import adr135_coverage as coverage
    import adr135_ppo as joint

from etg_gym.outcome import LONG_HORIZON

p = joint.p
ARMS = ("base", "red2")
ROSTERS = {"base": 0, "red2": 2}
HORIZON = LONG_HORIZON
TRAIN = 6
SEED_OFFSET = 14000


def plan():
    for i in range(TRAIN + 2):
        train = i < TRAIN
        det = not train and i == TRAIN
        phase = f"train{i+1:02d}" if train else ("det1" if det else "sample1")
        for arm in (ARMS if i % 2 == 0 else ARMS[::-1]):
            yield arm, phase, p.SEED + SEED_OFFSET + i, train, det


def initialize_arms():
    models, references, setups = {}, {}, {}
    for arm in ARMS:
        models[arm], references[arm], setups[arm] = joint.initialize(directed=True, landing=True)
    assert setups["base"] == setups["red2"]
    base = models["base"].policy.state_dict()
    red2 = models["red2"].policy.state_dict()
    assert all(torch.equal(base[k], red2[k]) for k in base)
    return models, references, setups


def episode(base, name, arm, model, seed, train, det, live):
    rejected = []
    roster = ROSTERS[arm]
    for attempt in range(4):
        folder = base / name / str(attempt)
        if not folder.exists():
            if not live:
                raise FileNotFoundError(folder)
            if attempt and not joint.t.wait_ready(joint.t.PERF_LOG, 90):
                raise TimeoutError("Need stable foreground game before retry")
            folder.mkdir(parents=True)
            print("Collecting", arm, name, attempt, flush=True)
            try:
                joint.capture(folder, name, model, seed, det, train, train,
                              roster=roster, horizon=HORIZON)
            except RuntimeError:
                if not (folder / "failure.json").exists():
                    raise
        if (folder / "failure.json").exists():
            reason = coverage.check_rejection(folder, name, model, seed, det=det, mix=train,
                                              bonus=train, roster=roster, horizon=HORIZON)
            rejected.append(reason)
            print("Rejected", arm, name, attempt, reason, flush=True)
            if attempt == 3:
                raise RuntimeError(reason)
            continue
        g, buf = joint.replay(folder, name, model, seed, det, train, train,
                              roster=roster, horizon=HORIZON)
        assert g["requests"] == g["starts"] == g["roll_groups"]["directed"]["starts"]
        assert g["candidate"] == round(min(joint.MAX_PAID, g["effective"]) * joint.BONUS, 6)
        assert abs(g["score"] - g["survival"] - (g["candidate"] if train else 0.)) < 1e-5
        assert g["seconds"] <= HORIZON + 1e-6
        g["rejected"] = rejected
        g["arm"] = arm
        g["roster"] = roster
        return g, buf
    raise RuntimeError("Retry limit reached")


def totals(games):
    out = {}
    for arm in ARMS:
        out[arm] = {}
        for prefix in ("train", "det", "sample"):
            batch = [g for k, g in games[arm].items() if k.startswith(prefix)]
            if not batch:
                continue
            result = {k: sum(g[k] for g in batch) for k in (
                "steps", "damage", "long_hits", "requests", "starts", "contacts", "roll_hits",
                "crossed", "matched", "effective", "locked", "candidate")}
            result.update(episodes=len(batch), clean=sum(g["damage"] == 0 for g in batch),
                          full=sum(g["reason"] == "timeout" for g in batch),
                          flagged=sum(bool(g["flags"]) for g in batch),
                          retries=sum(len(g["rejected"]) for g in batch),
                          max_dt=max(g["max_dt_ms"] for g in batch))
            if prefix == "train":
                result.update(kl=max(g["update"]["kl"] for g in batch),
                              base_kl=max(g["update"]["base_kl"] for g in batch),
                              adam_steps=batch[-1]["update"]["optimizer_steps"])
            out[arm][prefix] = result
    return out


def run(root: Path, live: bool):
    if not __debug__:
        raise RuntimeError("Assertions required")
    torch.set_num_threads(1)
    models, references, setups = initialize_arms()
    games = {arm: {} for arm in ARMS}
    try:
        if live:
            root.mkdir(parents=True, exist_ok=True)
            if not joint.t.wait_ready(joint.t.PERF_LOG, 120):
                raise TimeoutError("Need foreground fixed-room idle pause")
            for arm in ARMS:
                (root / arm).mkdir(parents=True, exist_ok=True)
        config = dict(models=setups, schedule=list(map(list, plan())), train_bonus=True,
                      eval_bonus=False, shuffle_seed_offset=1000, train_episodes=TRAIN,
                      roster_override=True, roster=ROSTERS, horizon=HORIZON)
        if live and not (root / "setup.json").exists():
            p.save_json(root / "setup.json", config)
        assert config == p.load(root / "setup.json")
        for arm, name, seed, train, det in plan():
            base = root / arm
            model = models[arm]
            if name == "det1":
                model.env.close()
                model = p.PPO.load(base / f"train{TRAIN:02d}.zip", device="cpu")
                model.policy.requires_grad_(False)
                model.policy.set_training_mode(False)
                models[arm] = model
            g, buf = episode(base, name, arm, model, seed, train, det, live)
            path = base / ((name if train else f"train{TRAIN:02d}") + ".zip")
            if train:
                np.random.seed(seed + config["shuffle_seed_offset"])
                g["update"] = joint.optimize(model, buf)
                if live and not path.exists():
                    pending = base / (name + ".pending.zip")
                    model.save(pending)
                    joint.t.verify_checkpoint(model, pending)
                    pending.rename(path)
            joint.t.verify_checkpoint(model, path)
            g["sha256"] = p.sha(path)
            if not train:
                assert g["sha256"] == games[arm][f"train{TRAIN:02d}"]["sha256"]
            references[arm].check()
            record = base / (name + ".json")
            if live and not record.exists():
                p.save_json(record, g)
            assert p.load(record) == g
            games[arm][name] = g
            if live:
                joint.prior.write(root / "progress.json", totals(games))
            print(arm, name, g["seconds"], g["damage"], g["starts"], g["effective"],
                  g["flags"], flush=True)
            if train and joint.prior.stop_reason(list(games[arm].values())):
                raise RuntimeError("Persistent severe behavior failures")
        assert totals(games) == p.load(root / "progress.json")
        print("Verified", len(list(plan())), "episodes", flush=True)
    finally:
        for model in models.values():
            if model.env is not None:
                model.env.close()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    run(args.root, args.live)
