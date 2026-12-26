"""ADR-140 stage 2 training: threat-gated roll attempt credit (annealed) + roll explore mixture.

Single arm (no base): roster 3 = two red BulletShotgunMan at the red2
offsets, 180s horizon. ADR-111 BC initialization, 9x68 landing policy.
24 training episodes + det1/sample1 frozen evaluation; same paired seed
offset 15000 as ADR-139 so train01..24, det1, sample1 are seed-paired.
Primary metric stays survival time (no criterion change).
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

import numpy as np
import torch

ROOT_DIR = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT_DIR), str(ROOT_DIR / "python")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

if __package__:
    from . import adr135_coverage as coverage
    from . import adr135_ppo as joint
else:
    import adr135_coverage as coverage
    import adr135_ppo as joint

from etg_gym.dodge import BONUS, MAX_PAID
from etg_gym.outcome import LONG_HORIZON

p = joint.p
ARMS = ("redonly",)
ROSTERS = {"redonly": 3}
HORIZON = LONG_HORIZON
TRAIN = 24
SEED_OFFSET = 15000
# (start_inclusive, end_exclusive, attempt_bonus_per_paid, roll_lambda) over train index 0..23.
STAGES = ((0, 8, .02, .2), (8, 16, .01, .1), (16, 24, 0., 0.))


def schedule(i: int) -> tuple[float, float]:
    """Pure function of training index i -> (attempt_bonus, roll_lambda)."""
    if type(i) is not int or not 0 <= i < TRAIN:
        raise ValueError(f"Invalid training index: {i}")
    for start, end, rate, lam in STAGES:
        if start <= i < end:
            return rate, lam
    raise AssertionError(f"No stage covers index {i}")


def attempt_summary(rows, rate: float) -> dict:
    """Read-only attempt-credit tally from raw roll evidence (never alters rows).

    Mirrors DodgeTracker(attempt_bonus=rate) exactly for an episode starting from a
    clean reset: roll starts are `info["roll_started"]` frames; eligible starts have
    `event["vulnerable"] and event["threats"] > 0`; at most MAX_PAID are paid.
    """
    if rate < 0 or rate > .1:
        raise ValueError(f"Invalid attempt rate: {rate}")
    starts = eligible = paid = 0
    for row in rows[1:]:
        info = row.get("info") or {}
        if not info.get("roll_started"):
            continue
        starts += 1
        event = row["raw"]["events"]["roll"]
        if not row["raw"]["player"]["rolling"]:
            raise ValueError("roll_started frame without rolling=True")
        if event["vulnerable"] and event["threats"] > 0:
            eligible += 1
            if rate and paid < MAX_PAID:
                paid += 1
    return dict(starts=starts, eligible=eligible, paid=paid, rate=rate,
                credit=round(paid * rate, 6))


def plan():
    for i in range(TRAIN + 2):
        train = i < TRAIN
        det = not train and i == TRAIN
        phase = f"train{i+1:02d}" if train else ("det1" if det else "sample1")
        for arm in ARMS:
            yield arm, phase, p.SEED + SEED_OFFSET + i, train, det


def episode_params(name: str, train: bool) -> tuple[float, float]:
    if not train:
        return 0.0, 0.0
    index = int(name.replace("train", "")) - 1
    return schedule(index)


def initialize_arms():
    models, references, setups = {}, {}, {}
    for arm in ARMS:
        models[arm], references[arm], setups[arm] = joint.initialize(directed=True, landing=True)
    return models, references, setups


def episode(base, name, arm, model, seed, train, det, live):
    rejected = []
    roster = ROSTERS[arm]
    rate, lam = episode_params(name, train)
    bonus = train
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
                joint.capture(folder, name, model, seed, det, train, bonus,
                              roster=roster, horizon=HORIZON, roll_lambda=lam, attempt_bonus=rate)
            except RuntimeError:
                if not (folder / "failure.json").exists():
                    raise
        if (folder / "failure.json").exists():
            reason = coverage.check_rejection(folder, name, model, seed, det=det, mix=train,
                                              bonus=bonus, roster=roster, horizon=HORIZON,
                                              roll_lambda=lam, attempt_bonus=rate)
            rejected.append(reason)
            print("Rejected", arm, name, attempt, reason, flush=True)
            if attempt == 3:
                raise RuntimeError(reason)
            continue
        g, buf = joint.replay(folder, name, model, seed, det, train, bonus,
                              roster=roster, horizon=HORIZON, roll_lambda=lam, attempt_bonus=rate)
        assert g["requests"] == g["starts"] == g["roll_groups"]["directed"]["starts"]
        rows = p.read_rows(folder / (name + ".jsonl"))
        att = attempt_summary(rows, rate if bonus else 0.)
        if bonus:
            assert att["credit"] == round(att["paid"] * rate, 6)
        assert abs(g["candidate"] - (min(MAX_PAID, g["effective"]) * joint.BONUS + att["credit"])) < 1e-6
        assert abs(sum(float(r["info"]["candidate_bonus"]) for r in rows[1:]) - g["candidate"]) < 1e-6
        assert all(abs(float(r["info"]["applied_bonus"])
                       - (float(r["info"]["candidate_bonus"]) if bonus else 0.)) < 1e-9 for r in rows[1:])
        assert abs(g["score"] - g["survival"] - (g["candidate"] if bonus else 0.)) < 1e-5
        assert g["seconds"] <= HORIZON + 1e-6
        g["attempt_paid"] = att["paid"]
        g["attempt_eligible"] = att["eligible"]
        g["attempt_bonus_rate"] = rate if bonus else 0.
        g["attempt_credit"] = att["credit"]
        g["roll_lambda"] = lam if train else 0.0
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
                "crossed", "matched", "effective", "locked", "candidate", "attempt_paid")}
            result.update(episodes=len(batch), clean=sum(g["damage"] == 0 for g in batch),
                          full=sum(g["reason"] == "timeout" for g in batch),
                          flagged=sum(bool(g["flags"]) for g in batch),
                          retries=sum(len(g["rejected"]) for g in batch),
                          attempt_credit=round(sum(g["attempt_credit"] for g in batch), 6),
                          max_dt=max(g["max_dt_ms"] for g in batch))
            if prefix == "train":
                result.update(kl=max(g["update"]["kl"] for g in batch),
                              base_kl=max(g["update"]["base_kl"] for g in batch),
                              adam_steps=batch[-1]["update"]["optimizer_steps"])
            out[arm][prefix] = result
    # Stage-segmented totals so A/B/C are reported without manual slicing.
    stages = {}
    for label, (a, b, rate, lam) in zip(("A", "B", "C"), STAGES):
        keys = [f"train{i+1:02d}" for i in range(a, b)]
        # Partial dictionaries occur during live progress writes; once all episodes
        # are present `batch` equals the full segment (final assert unchanged).
        batch = [games[arm][k] for k in keys if k in games[arm]]
        stages[label] = dict(
            episodes=len(batch), attempt_bonus_rate=rate, roll_lambda=lam,
            full=sum(g["reason"] == "timeout" for g in batch),
            damage=round(sum(g["damage"] for g in batch), 6),
            starts=sum(g["starts"] for g in batch),
            attempt_eligible=sum(g["attempt_eligible"] for g in batch),
            attempt_paid=sum(g["attempt_paid"] for g in batch),
            crossed=sum(g["crossed"] for g in batch), matched=sum(g["matched"] for g in batch),
            effective=sum(g["effective"] for g in batch),
            long_hits=sum(g["long_hits"] for g in batch),
        )
    out["stages"] = stages
    return out


def load_resumed_model(path: Path, reference_model):
    """Load a saved checkpoint for further optimization, carrying over sb3 logger.

    `PPO.load` (without `env`) leaves `_logger` unset, which makes `model.train()`
    raise `AttributeError`. Optimizer state and weights come from the checkpoint;
    only the logger object is borrowed from the live model (or built fresh).
    """
    loaded = p.PPO.load(path, device="cpu")
    logger_obj = getattr(reference_model, "_logger", None)
    if logger_obj is None:
        from stable_baselines3.common import utils
        logger_obj = utils.configure_logger(loaded.verbose, None, "ppo", False)
    loaded._logger = logger_obj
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
                      explore_stages=[list(s) for s in STAGES], attempt_max_paid=MAX_PAID,
                      survival_formula="0.1*seconds - loss - 3*death (unchanged)",
                      effective_rule="ADR-135 unchanged", seed_offset=SEED_OFFSET)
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
            path = base / ((name if train else f"train{TRAIN:02d}") + ".zip")
            record = base / (name + ".json")
            resumed = record.exists()
            # Replay always runs under the policy that was active *before* this
            # episode's update, matching recorded actions/logp byte-for-byte.
            g, buf = episode(base, name, arm, model, seed, train, det, live)
            if resumed:
                # Resume path: never optimize an already-saved episode twice.
                # Restore the exact post-episode checkpoint after replay.
                saved = p.load(record)
                assert g == {k: saved[k] for k in g}, (arm, name, "replay differs from saved record")
                assert path.exists() and saved["sha256"] == p.sha(path)
                g = saved
                if train:
                    if model.env is not None:
                        model.env.close()
                    model = load_resumed_model(path, model)
                    models[arm] = model
            else:
                if train:
                    rate, lam = episode_params(name, True)
                    np.random.seed(seed + config["shuffle_seed_offset"])
                    g["update"] = joint.optimize(model, buf, roll_lambda=lam)
                    if live and not path.exists():
                        pending = base / (name + ".pending.zip")
                        model.save(pending)
                        joint.t.verify_checkpoint(model, pending)
                        pending.rename(path)
                joint.t.verify_checkpoint(model, path)
                g["sha256"] = p.sha(path)
                if not train:
                    assert g["sha256"] == games[arm][f"train{TRAIN:02d}"]["sha256"]
                if live and not record.exists():
                    p.save_json(record, g)
            references[arm].check()
            assert p.load(record) == g
            games[arm][name] = g
            if live:
                joint.prior.write(root / "progress.json", totals(games))
            print(arm, name, g["seconds"], g["damage"], g["starts"], g["attempt_paid"],
                  g["effective"], g["flags"], flush=True)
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
