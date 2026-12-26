"""ADR-141 stage 2 training: geometric guided roll exploration (p_guide anneal).

R1 reward (attempt_bonus=0, effective +0.02 on training episodes only), roll_lambda=0
throughout. Roster 3 (2 Red), 180s, 24 training + det1/sample1, seed offset 15000
paired with ADR-139/140. Only run after stage 1 hard gate AND explicit user approval.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import torch

ROOT_DIR = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT_DIR), str(ROOT_DIR / "python"), str(ROOT_DIR / "scripts")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

if __package__:
    from . import adr135_ppo as joint
    from . import adr141_guided_roll as g
else:
    import adr135_ppo as joint
    import adr141_guided_roll as g

from etg_gym.dodge import BONUS, MAX_PAID

p = joint.p
ARMS = ("redonly",)
ROSTERS = {"redonly": 3}
HORIZON = g.HORIZON_180
TRAIN = g.TRAIN
SEED_OFFSET = g.SEED_OFFSET
STAGES = g.STAGES


def schedule(i: int) -> float:
    return g.schedule(i)


def episode_params(name: str, train: bool) -> float:
    return g.episode_p_guide(name, train)


def plan():
    yield from g.plan()


def initialize_arms():
    models, references, setups = {}, {}, {}
    for arm in ARMS:
        models[arm], references[arm], setups[arm] = joint.initialize(directed=True, landing=True)
    return models, references, setups


def episode(base, name, arm, model, seed, train, det, live):
    rejected = []
    roster = ROSTERS[arm]
    pg = episode_params(name, train)
    bonus = train
    for attempt in range(4):
        folder = base / name / str(attempt)
        if not folder.exists():
            if not live:
                raise FileNotFoundError(folder)
            if attempt and not joint.t.wait_ready(joint.t.PERF_LOG, 90):
                raise TimeoutError("Need stable foreground game before retry")
            folder.mkdir(parents=True)
            print("Collecting", arm, name, attempt, "p_guide", pg, flush=True)
            try:
                g.guided_capture(folder, name, model, seed, det, train, bonus,
                                 roster=roster, horizon=HORIZON, p_guide=pg)
            except RuntimeError:
                if not (folder / "failure.json").exists():
                    raise
        if (folder / "failure.json").exists():
            reason = g.guided_check_rejection(folder, name, model, seed, det=det, mix=train,
                                              bonus=bonus, roster=roster, horizon=HORIZON,
                                              p_guide=pg)
            rejected.append(reason)
            print("Rejected", arm, name, attempt, reason, flush=True)
            if attempt == 3:
                raise RuntimeError(reason)
            continue
        stats, buf = g.guided_replay(folder, name, model, seed, det, train, bonus,
                                     roster=roster, horizon=HORIZON, p_guide=pg)
        rows = p.read_rows(folder / (name + ".jsonl"))
        expected_candidate = min(MAX_PAID, stats["effective"]) * BONUS
        assert abs(stats["candidate"] - expected_candidate) < 1e-6
        assert abs(sum(float(r["info"]["candidate_bonus"]) for r in rows[1:]) - stats["candidate"]) < 1e-6
        assert all(abs(float(r["info"]["applied_bonus"])
                       - (float(r["info"]["candidate_bonus"]) if bonus else 0.)) < 1e-9
                   for r in rows[1:])
        assert abs(stats["score"] - stats["survival"] - (stats["candidate"] if bonus else 0.)) < 1e-5
        assert stats["seconds"] <= HORIZON + 1e-6
        stats["p_guide"] = pg if train else 0.0
        stats["roll_lambda"] = 0.0
        stats["attempt_bonus_rate"] = 0.0
        stats["rejected"] = rejected
        stats["arm"] = arm
        stats["roster"] = roster
        return stats, buf
    raise RuntimeError("Retry limit reached")


def totals(games):
    out = {}
    for arm in ARMS:
        out[arm] = {}
        for prefix in ("train", "det", "sample"):
            batch = [g0 for k, g0 in games[arm].items() if k.startswith(prefix)]
            if not batch:
                continue
            result = {k: sum(g0[k] for g0 in batch) for k in (
                "steps", "damage", "long_hits", "requests", "starts", "contacts", "roll_hits",
                "crossed", "matched", "effective", "locked", "candidate")}
            result.update(episodes=len(batch), clean=sum(g0["damage"] == 0 for g0 in batch),
                          full=sum(g0["reason"] == "timeout" for g0 in batch),
                          flagged=sum(bool(g0["flags"]) for g0 in batch),
                          retries=sum(len(g0["rejected"]) for g0 in batch),
                          max_dt=max(g0["max_dt_ms"] for g0 in batch))
            if prefix == "train":
                result.update(kl=max(g0["update"]["kl"] for g0 in batch),
                              base_kl=max(g0["update"]["base_kl"] for g0 in batch),
                              adam_steps=batch[-1]["update"]["optimizer_steps"])
            out[arm][prefix] = result
    stages = {}
    for label, (a, b, pg) in zip(("A", "B", "C"), STAGES):
        keys = [f"train{i+1:02d}" for i in range(a, b)]
        batch = [games[arm][k] for k in keys if k in games[arm]]
        stages[label] = dict(
            episodes=len(batch), p_guide=pg,
            full=sum(g0["reason"] == "timeout" for g0 in batch),
            damage=round(sum(g0["damage"] for g0 in batch), 6),
            starts=sum(g0["starts"] for g0 in batch),
            crossed=sum(g0["crossed"] for g0 in batch), matched=sum(g0["matched"] for g0 in batch),
            effective=sum(g0["effective"] for g0 in batch),
            long_hits=sum(g0["long_hits"] for g0 in batch),
        )
    out["stages"] = stages
    return out


def load_resumed_model(path: Path, reference_model):
    loaded = p.PPO.load(path, device="cpu")
    logger_obj = getattr(reference_model, "_logger", None)
    if logger_obj is None:
        from stable_baselines3.common import utils
        logger_obj = utils.configure_logger(loaded.verbose, None, "ppo", False)
    loaded._logger = logger_obj
    loaded._current_progress_remaining = 1.0
    loaded.policy.set_training_mode(False)
    return loaded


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
                      roster_override=True, roster=ROSTERS, horizon=HORIZON,
                      guide_stages=[list(s) for s in STAGES], p_guide_fallback=0.0,
                      guide_mode=g.GUIDE_MODE, attempt_bonus_rate=0.0, roll_lambda=0.0,
                      reward_scheme="R1",
                      survival_formula="0.1*seconds - loss - 3*death (unchanged)",
                      effective_rule="ADR-135 unchanged", seed_offset=SEED_OFFSET)
        if live and not (root / "setup.json").exists():
            p.save_json(root / "setup.json", config)
        assert config == p.load(root / "setup.json")
        for arm, name, seed, train, det in plan():
            base = root / arm
            model = models[arm]
            if name == "det1":
                if model.env is not None:
                    model.env.close()
                model = p.PPO.load(base / f"train{TRAIN:02d}.zip", device="cpu")
                model.policy.requires_grad_(False)
                model.policy.set_training_mode(False)
                models[arm] = model
            path = base / ((name if train else f"train{TRAIN:02d}") + ".zip")
            record = base / (name + ".json")
            resumed = record.exists()
            g_stats, buf = episode(base, name, arm, model, seed, train, det, live)
            if resumed:
                saved = p.load(record)
                # New diagnostic fields (e.g. batch_logp_abs_err) may be absent in pre-fix saves.
                assert set(g_stats) - set(saved) <= {"batch_logp_abs_err"}, (arm, name, "unexpected fields")
                for k, v in saved.items():
                    if k in g_stats:
                        assert g_stats[k] == v, (arm, name, k, g_stats[k], v)
                if train:
                    assert "batch_logp_abs_err" not in saved or saved["batch_logp_abs_err"] == g_stats["batch_logp_abs_err"]
                assert path.exists() and saved["sha256"] == p.sha(path)
                g_stats = saved
                if train:
                    if model.env is not None:
                        model.env.close()
                    model = load_resumed_model(path, model)
                    models[arm] = model
            else:
                if train:
                    np.random.seed(seed + config["shuffle_seed_offset"])
                    g_stats["update"] = joint.optimize(model, buf, roll_lambda=0.0)
                    if live and not path.exists():
                        pending = base / (name + ".pending.zip")
                        model.save(pending)
                        joint.t.verify_checkpoint(model, pending)
                        pending.rename(path)
                joint.t.verify_checkpoint(model, path)
                g_stats["sha256"] = p.sha(path)
                if not train:
                    assert g_stats["sha256"] == games[arm][f"train{TRAIN:02d}"]["sha256"]
                if live and not record.exists():
                    p.save_json(record, g_stats)
            references[arm].check()
            assert p.load(record) == g_stats
            games[arm][name] = g_stats
            if live:
                joint.prior.write(root / "progress.json", totals(games))
            print(arm, name, g_stats["seconds"], g_stats["damage"], g_stats["starts"],
                  g_stats["matched"], g_stats["effective"], g_stats["flags"], flush=True)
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
