"""Paired short PPO experiment. Replay by default, no checkpoint selection."""
import argparse
from pathlib import Path

import numpy as np
import torch

if __package__:
    from . import adr135_coverage as coverage
else:
    import adr135_coverage as coverage

j, p = coverage.joint, coverage.p
TRAIN = 8
ARMS = ("obs65", "obs68")


def plan():
    for i in range(TRAIN + 4):
        train = i < TRAIN
        det = not train and (i-TRAIN) % 2 == 0
        phase = f"train{i+1:02d}" if train else ("det" if det else "sample") + str(1+(i-TRAIN)//2)
        for arm in (ARMS if i % 2 == 0 else ARMS[::-1]):
            yield arm, phase, p.SEED+12000+i, train, det


def episode(root, name, model, seed, train, det, live):
    rejected = []
    for attempt in range(4):
        folder = root/name/str(attempt)
        if not folder.exists():
            if not live:
                raise FileNotFoundError(folder)
            if attempt and not j.t.wait_ready(j.t.PERF_LOG, 90):
                raise TimeoutError("Need stable foreground game before retry")
            folder.mkdir(parents=True)
            print("Collecting", root.name, name, attempt, flush=True)
            try:
                j.capture(folder, name, model, seed, det, train, train)
            except RuntimeError:
                if not (folder/"failure.json").exists():
                    raise
        if (folder/"failure.json").exists():
            reason = coverage.check_rejection(folder, name, model, seed, det=det, mix=train, bonus=train)
            rejected.append(reason)
            print("Rejected", name, attempt, reason, flush=True)
            continue
        g, buf = j.replay(folder, name, model, seed, det, train, train)
        assert g["requests"] == g["starts"] == g["roll_groups"]["directed"]["starts"]
        assert g["candidate"] == round(min(j.MAX_PAID, g["effective"])*j.BONUS, 6)
        assert abs(g["score"]-g["survival"]-(g["candidate"] if train else 0.)) < 1e-5
        g["rejected"] = rejected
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
                "steps", "damage", "long_hits", "starts", "contacts", "roll_hits", "crossed",
                "matched", "effective", "locked", "candidate")}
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


def run(root, live):
    models, setup, references = {}, {}, {}
    games = {arm: {} for arm in ARMS}
    try:
        for arm in ARMS:
            models[arm], references[arm], setup[arm] = j.initialize(directed=True, landing=arm == "obs68")
            if live:
                (root/arm).mkdir(parents=True, exist_ok=True)
        config = dict(models=setup, schedule=list(map(list, plan())), train_bonus=True, eval_bonus=False,
                      shuffle_seed_offset=1000, train_episodes=TRAIN)
        if live and not (root/"setup.json").exists():
            p.save_json(root/"setup.json", config)
        assert config == p.load(root/"setup.json")
        for arm, name, seed, train, det in plan():
            base = root/arm
            model = models[arm]
            if name == "det1":
                model.env.close()
                model = p.PPO.load(base/f"train{TRAIN:02d}.zip", device="cpu")
                model.policy.requires_grad_(False)
                model.policy.set_training_mode(False)
                models[arm] = model
            g, buf = episode(base, name, model, seed, train, det, live)
            path = base/((name if train else f"train{TRAIN:02d}")+".zip")
            if train:
                np.random.seed(seed+config["shuffle_seed_offset"])
                g["update"] = j.optimize(model, buf)
                if live and not path.exists():
                    pending = base/(name+".pending.zip")
                    model.save(pending)
                    j.t.verify_checkpoint(model, pending)
                    pending.rename(path)
            j.t.verify_checkpoint(model, path)
            g["sha256"] = p.sha(path)
            if not train:
                assert g["sha256"] == games[arm][f"train{TRAIN:02d}"]["sha256"]
            references[arm].check()
            record = base/(name+".json")
            if live and not record.exists():
                p.save_json(record, g)
            assert p.load(record) == g
            games[arm][name] = g
            if live:
                j.prior.write(root/"progress.json", totals(games))
            print(arm, name, g["seconds"], g["damage"], g["starts"], g["effective"],
                  g["flags"], flush=True)
            if train and j.prior.stop_reason(list(games[arm].values())):
                raise RuntimeError("Persistent severe behavior failures")
        assert totals(games) == p.load(root/"progress.json")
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
