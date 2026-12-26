"""ADR-147 offline settlement audit and paired, frozen live sampling."""
import argparse
import hashlib
import subprocess
from pathlib import Path

import numpy as np
import torch

from etg_gym import roll_ppo as rp
from etg_gym.dodge import DodgeTracker
from etg_gym.outcome import outcome_step
from etg_gym.roll_credit_audit import audit_windows, candidate_mask, payments
from etg_gym.roll_guide import threat_bullets

HISTORY = rp.ROOT / "artifacts/adr146_cross_potential/train_20261225_163116/redonly"
ARMS = {k: rp.preset_config("adr147_" + k) for k in ("mix", "base")}
ORDER = [("mix", 1), ("base", 1), ("base", 2), ("mix", 2)]


def check_windows(rows):
    cases = audit_windows(rows)
    old, new = [DodgeTracker(rows[0]["raw"], effective_bonus=.5, effective_max_paid=None,
                             independent_settlement=b) for b in (False, True)]
    settled = []
    for i, r in enumerate(rows[1:], 1):
        prev, raw = rows[i-1]["raw"], r["raw"]
        outcome = outcome_step(prev["time"] - rows[0]["raw"]["time"], raw["time"] - prev["time"],
                               prev["player"]["hp"], raw["player"]["hp"],
                               raw["events"]["death_count"] > prev["events"]["death_count"],
                               horizon=180.)
        assert outcome.loss == r["info"]["damage_taken"] and outcome.terminal == r["terminated"]
        prior = old.step(raw, outcome)
        assert prior.effective == r["info"]["effective_dodge"]
        assert prior.candidate_bonus == r["info"]["applied_bonus"]
        for event in new.step(raw, outcome).settlements:
            assert event.native and event.credit == .5
            settled.append((event.roll_id, i))
    assert settled == [(c["roll_id"], c["end"]) for c in cases if c["clean"]]
    return cases


def actionable(raw):
    p = raw["player"]
    return not (p["rolling"] or p["invuln"] or p["dodge_cd"] > 0)


@torch.no_grad()
def paired_sampling(obs, masks, threats, repeats=128):
    model, _ = rp.build_initial_model(ARMS["mix"])
    x = torch.as_tensor(np.asarray(obs, dtype=np.float32))
    good, threat = torch.tensor(masks), torch.tensor(threats, dtype=torch.bool)
    assert (len(obs), int(threat.sum()), int(good.any(1).sum()), int(good.sum())) == (16195, 649, 409, 558)
    result = {}
    for arm, cfg in ARMS.items():
        torch.manual_seed(rp.SEED)
        with model.policy.mixed(cfg.sharpen_moves):
            dist = model.policy.get_distribution(x)
            joint = dist.joint()[:, :, 1]
            counts = torch.zeros_like(joint)
            for _ in range(repeats):
                m, button = dist.sample().unbind(1)
                assert not ((m == 0) & (button == 1)).any()
                counts[torch.arange(len(x)), m] += button.float()
            metrics = {}
            for key, frames, mask in (("candidate", good.any(1), good),
                                      ("threat", threat, True), ("idle", ~threat, True)):
                n = int(frames.sum())
                prob = float((joint * mask)[frames].sum() / n)
                hits = int((counts * mask)[frames].sum())
                metrics[key] = dict(frames=n, probability=prob, samples=n * repeats,
                                    hits=hits, sampled_rate=hits / (n * repeats))
            result[arm] = metrics
    model.env.close()
    return dict(seed=rp.SEED, repeats=repeats, arms=result, initial_sha256=ARMS["mix"].init_sha256)


def offline():
    obs, masks, threats, history = [], [], [], {}
    for key, base, numbers, expected in (
        ("adr144", (rp.ROOT / rp.PRESETS["adr145"].init_from).parent, range(17, 25), (10, 3, 10)),
        ("adr145", (rp.ROOT / ARMS["mix"].init_from).parent, range(1, 17), (15, 5, 12)),
        ("adr146", HISTORY, range(1, 14), (14, 4, 12)),
    ):
        events = []
        for number in numbers:
            name = f"train{number:02}"
            meta = rp.load_json(base / (name + ".json"))
            assert not meta["p_guide"] and not meta["rejected"]
            rows = rp.read_rows(base / name / "0" / (name + ".jsonl"))
            assert len(rows) == meta["steps"] + 1
            cases = check_windows(rows)
            assert len(cases) == meta["matched"]
            events.extend(dict(episode=name, **e) for e in cases)
            if key == "adr146":
                for row in rows[:-1]:
                    raw = row["raw"]
                    if actionable(raw):
                        obs.append(row["obs"])
                        masks.append(candidate_mask(raw))
                        threats.append(bool(threat_bullets(raw)))
        totals = len(events), sum(e["recorded"] for e in events), sum(e["clean"] for e in events)
        assert totals == expected, totals
        print(key, "matched, old, independent", totals, flush=True)
        history[key] = dict(totals=totals, events=events)
    return dict(history=history, sampling=paired_sampling(obs, masks, threats))


def behavior(rows):
    cases = audit_windows(rows)
    paid = payments(rows)
    assert sum(p["effective"] > 0 for p in paid.values()) == sum(c["clean"] for c in cases)
    counts = dict(opportunities=0, aimed=0, aimed_roll=0, idle_starts=0)
    for prev, r in zip(rows, rows[1:]):
        ev = r["raw"]["events"]["roll"]
        if r["info"]["roll_started"] and ev["vulnerable"] and not ev["threats"]:
            counts["idle_starts"] += 1
        good = candidate_mask(prev["raw"])
        if any(good):
            counts["opportunities"] += 1
            move, button = r["action"]
            counts["aimed"] += int(good[move])
            counts["aimed_roll"] += int(good[move] and button)
    return dict(**counts, windows=cases, payments={str(k): v for k, v in paid.items()})


def trial_update(model, buf, cfg, seed):
    # The buffer is bound to this episode's private model. Discard both afterwards.
    np.random.seed(seed + 1000)
    update = rp.optimize(model, buf, cfg)
    digest = hashlib.sha256()
    for x in model.policy.state_dict().values():
        digest.update(x.detach().numpy().tobytes())
    for state in model.policy.optimizer.state_dict()["state"].values():
        for x in state.values():
            digest.update(x.detach().numpy().tobytes())
    return dict(**update, weights_adam_sha256=digest.hexdigest())


def frozen(root, live):
    setup = dict(order=list(map(list, ORDER)), frozen=True, trial_update_on_pair=1,
                 arms={k: cfg.setup_dict() for k, cfg in ARMS.items()})
    if live:
        root.mkdir(parents=True, exist_ok=False)
        dll = rp.PERF_LOG.parent / "plugins/EtgGym/EtgGym.dll"
        assert rp.sha256(dll) == rp.EXPECTED_DLL_SHA256
        rp.save_new_json(root / "setup.json", setup)
        rp.save_new_json(root / "version.json", dict(
            dll=rp.sha256(dll),
            commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
            status=subprocess.check_output(["git", "status", "--short"], text=True).splitlines(),
            code={p.name: rp.sha256(p) for p in
                  [Path(__file__), *sorted(Path(rp.__file__).parent.glob("*.py"))]}))
    else:
        assert setup == rp.load_json(root / "setup.json")
    for arm, pair in ORDER:
        cfg = ARMS[arm]
        _, name, seed, train, det = list(cfg.plan())[pair - 1]
        model, bc = rp.build_initial_model(cfg)
        try:
            if live and not rp.wait_ready(rp.PERF_LOG, 90):
                raise TimeoutError("Need focused, idle owned pause")
            stats, buf, folder = rp.run_single_episode(root / arm, name, arm, model, seed,
                                                       train, det, live, cfg, max_attempts=2)
            assert not model.num_timesteps and not model.policy.optimizer.state
            assert not stats["injected_effective"] and stats["guide_trace"]["native"] == stats["steps"]
            assert stats["joint_error"] < 1e-3
            rows = rp.read_rows(folder / (name + ".jsonl"))
            stats["behavior"] = behavior(rows)
            if pair == 1:
                stats["trial_update"] = trial_update(model, buf, cfg, seed)
            bc.check()
            record = root / arm / (name + ".json")
            if live:
                rp.save_new_json(record, stats)
            else:
                assert stats == rp.load_json(record)
            print("Verified", arm, pair, stats["seconds"], stats["starts"], stats["matched"],
                  stats["effective"], stats["damage"], flush=True)
        finally:
            model.env.close()


def main():
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    torch.set_num_threads(1)
    if args.live or args.verify:
        frozen(args.output, args.live)
    else:
        result = offline()
        rp.save_new_json(args.output, result)
        print(result["sampling"])


if __name__ == "__main__":
    main()
