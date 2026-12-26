"""ADR-149 interleaved PPO comparison. Use --verify for read-only replay."""
import argparse
from dataclasses import replace
from pathlib import Path
import subprocess

import numpy as np
import torch

from etg_gym import roll_ppo as rp
from etg_gym.roll_credit_audit import audit_windows

N = 6
ARMS = {arm: replace(rp.preset_config(preset), train_episodes=N,
                     stages=((0, N, 0.),), aux_stages=((0, N, 0., 0.),))
        for arm, preset in (("due", "adr147_mix"), ("launch", "adr148_mix"))}


def schedule():
    assert replace(ARMS["due"], name="adr148_mix", credit_at_launch=True) == ARMS["launch"]
    for i, (_, name, seed, train, det) in enumerate(ARMS["due"].plan()):
        for arm in (("launch", "due") if i % 2 else ("due", "launch")):
            yield arm, name, seed, train, det


def audit(rows, stats, cfg, train):
    windows = audit_windows(rows)
    good = [c for c in windows if c["clean"]]
    assert len(good) == stats["native_effective"] == stats["effective"]
    assert stats["guide_trace"]["native"] == stats["steps"] and not stats["p_guide"]
    assert stats["bonus_enabled"] == train and stats["training"] == train
    assert stats["joint_error"] < .001
    if cfg.credit_at_launch:
        expected = [dict(roll_id=e["roll_id"], launch=e["step"], settled=e["end"],
                         amount=cfg.effective_bonus) for e in good] if train else []
        assert stats["credit_transfers"] == expected
    starts = [r["raw"]["events"]["roll"] for r in rows[1:] if r["info"]["roll_started"]]
    assert len(starts) == stats["starts"]
    stats["idle"] = sum(e["vulnerable"] and not e["threats"] for e in starts)
    stats["threat"] = sum(e["threats"] > 0 for e in starts)
    stats["paid"] = sum(r["info"]["applied_bonus"] for r in rows[1:])
    assert stats["paid"] == (len(good) * cfg.effective_bonus if train else 0.)
    if not train:
        assert stats["score"] == stats["survival"] and stats["cross_potential_paid"] == 0.


def summarize(batch):
    total = sum(g["seconds"] for g in batch)
    out = dict(episodes=len(batch), seconds=total, mean_s=total / len(batch),
               full=sum(g["reason"] == "timeout" for g in batch),
               pinned=sum(g["pinned"] for g in batch) / len(batch),
               max_dt=max(g["max_dt_ms"] for g in batch),
               retries=sum(len(g["rejected"]) for g in batch))
    for k in ("steps", "starts", "threat", "matched", "effective", "idle", "roll_hits",
              "damage", "contacts", "long_hits", "paid", "crossed", "locked"):
        out[k] = sum(g[k] for g in batch)
    for k in ("effective", "idle", "roll_hits"):
        out[k + "_min"] = out[k] * 60 / total
    if batch[0]["training"]:
        out["max_kl"] = max(g["update"][k] for g in batch for k in ("base_kl", "kl"))
    return out


def report(games):
    data = {}
    for arm, records in games.items():
        train = [g for name, g in records.items() if name.startswith("train")]
        data[arm] = dict(train=summarize(train), after_first=summarize(train[1:]),
                         det=summarize([records["det1"]]), sample=summarize([records["sample1"]]))
    a, b = data["due"]["train"], data["launch"]["train"]
    checks = dict(effective=b["effective_min"] > a["effective_min"],
                  idle=b["idle_min"] <= a["idle_min"], hits=b["roll_hits_min"] <= a["roll_hits_min"],
                  survival=b["mean_s"] >= a["mean_s"],
                  frozen=any(data["launch"][k]["effective"] > 0 for k in ("det", "sample")))
    return dict(arms=data, checks=checks, expand=all(checks.values()))


def run(root, live):
    torch.set_num_threads(1)
    bc = rp.FrozenBC()
    setup = dict(arms={k: cfg.setup_dict() for k, cfg in ARMS.items()},
                 order=list(map(list, schedule())), bc_sha=bc.digest, shuffle_offset=1000)
    if live:
        root.mkdir(parents=True, exist_ok=False)
        dll = rp.PERF_LOG.parent / "plugins/EtgGym/EtgGym.dll"
        assert rp.sha256(dll) == rp.EXPECTED_DLL_SHA256
        rp.save_new_json(root / "setup.json", setup)
        rp.save_new_json(root / "version.json", dict(
            dll=rp.sha256(dll), commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
            status=subprocess.check_output(["git", "status", "--short"], text=True).splitlines(),
            code={p.name: rp.sha256(p) for p in [Path(__file__), *Path(rp.__file__).parent.glob("*.py")]}))
        if not rp.wait_ready(rp.PERF_LOG, 120):
            raise TimeoutError("Foreground pause required")
    else:
        before = rp._snapshot_shas(root)
        assert rp.load_json(root / "setup.json") == setup

    models = {k: rp.build_initial_model(cfg, bc=bc)[0] for k, cfg in ARMS.items()}
    games = {k: {} for k in ARMS}
    try:
        for arm, name, seed, train, det in schedule():
            cfg, base, model = ARMS[arm], root / arm, models[arm]
            checkpoint = base / ((name if train else f"train{N:02}") + ".zip")
            record = base / (name + ".json")
            if det:
                model.env.close()
                model = models[arm] = rp.load_roll_weights(checkpoint, model, freeze=True)
            stats, buf, folder = rp.run_single_episode(base, name, arm, model, seed, train, det, live, cfg)
            audit(rp.read_rows(folder / (name + ".jsonl")), stats, cfg, train)
            if train:
                np.random.seed(seed + setup["shuffle_offset"])
                stats["update"] = rp.optimize(model, buf, cfg)
                if live:
                    pending = base / (name + ".pending.zip")
                    model.save(pending)
                    rp.verify_checkpoint(model, pending)
                    pending.rename(checkpoint)
            rp.verify_checkpoint(model, checkpoint)
            stats["sha256"] = rp.sha256(checkpoint)
            if not train:
                assert stats["sha256"] == games[arm][f"train{N:02}"]["sha256"]
            if live:
                rp.save_new_json(record, stats)
            assert stats == rp.load_json(record), (arm, name)
            bc.check()
            games[arm][name] = stats
            if live:
                rp.write_atomic(root / "progress.json", games)
            print("Verified", arm, name, stats["seconds"], "loss", stats["damage"], "starts", stats["starts"],
                  "matched", stats["matched"], "effective", stats["effective"], "idle", stats["idle"],
                  "roll_hits", stats["roll_hits"], "flags", stats["flags"], flush=True)
            if train and rp.stop_reason(list(games[arm].values())):
                raise RuntimeError("Persistent severe behavior failures")
        result = report(games)
        if live:
            rp.save_new_json(root / "report.json", result)
        assert games == rp.load_json(root / "progress.json")
        assert result == rp.load_json(root / "report.json")
        if not live:
            assert rp._snapshot_shas(root) == before
        print("PASS", "live" if live else "read-only", result["checks"], flush=True)
    finally:
        for model in models.values():
            model.env.close()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    run(args.root, args.live)
