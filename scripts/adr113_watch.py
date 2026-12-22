"""One deterministic episode with the unmodified ADR-111 BC policy."""
import argparse
from itertools import groupby
import json
from math import hypot
from pathlib import Path

import numpy as np
import torch

if __package__:
    from .adr100_episodes import (PPO, SEED, collect, decision, frame_ok, read_rows, replay_env,
                                  save_json, summarize, traced_arena, verify_wire)
    from .adr101_ppo import ROOT, StopMonitor
    from .adr102_coverage import describe
    from .adr103_temperature import counts
    from .adr110_clean import REPORTS, sha
else:
    from adr100_episodes import (PPO, SEED, collect, decision, frame_ok, read_rows, replay_env,
                                save_json, summarize, traced_arena, verify_wire)
    from adr101_ppo import ROOT, StopMonitor
    from adr102_coverage import describe
    from adr103_temperature import counts
    from adr110_clean import REPORTS, sha

from etg_gym.mpc import paths, threat_gaps

SOURCE = ROOT / "artifacts/adr111_paired_bc/zero_bc.zip"


class FrozenBC:
    """The clock remains in the environment tape only."""
    def __init__(self):
        reference = json.loads((REPORTS / "adr111-paired-bc.json").read_text(encoding="utf8"))
        self.digest = sha(SOURCE)
        assert self.digest == reference["zero_sha256"] and reference["seed"] == SEED == 20261221
        self.bc = PPO.load(SOURCE, device="cpu")
        assert self.bc.num_timesteps == 0 and self.bc.seed == SEED
        assert self.bc.observation_space.shape == (9, 16) and self.bc.action_space.n == 9
        p = self.bc.policy
        assert not p.features_extractor.fixed_penalty
        p.requires_grad_(False)
        p.set_training_mode(False)
        self.initial = {k: v.clone() for k, v in p.state_dict().items()}
        self.policy = self

    def set_training_mode(self, mode):
        assert not mode
        self.bc.policy.set_training_mode(False)

    def __call__(self, x, deterministic):
        assert deterministic and x.shape[-2:] == (9, 17)
        return self.bc.policy(x[..., :16], deterministic=True)

    def predict(self, x, deterministic):
        assert deterministic and x.shape[-2:] == (9, 17)
        return self.bc.predict(x[..., :16], deterministic=True)

    def check(self):
        assert self.digest == sha(SOURCE)
        assert all(torch.equal(v, self.initial[k]) for k, v in self.bc.policy.state_dict().items())


def prepare():
    torch.set_num_threads(1)
    model = FrozenBC()
    x = np.zeros((9, 17), dtype=np.float32)
    a = decision(model, x, True)
    x[:, -1] = 1
    assert decision(model, x, True) == a == decision(model.bc, x[:, :-1].copy(), True)
    model.check()
    return model


def capture(folder, model):
    folder.mkdir(parents=True, exist_ok=False)
    env = traced_arena()
    try:
        print("Starting deterministic BC", model.digest, flush=True)
        rows = collect(folder, "det", env, model, SEED, det=True, monitor=StopMonitor(True))
        print(len(rows)-1, rows[-1]["info"]["episode_reason"], flush=True)
    finally:
        env.close()
        model.check()


def stop_runs(rows):
    """Steps are one-based. The reset is not a stop, and an unfinished stop has no exit."""
    actions = [r["action"] for r in rows]
    runs = []
    for moving, span in groupby(range(1, len(rows)), key=lambda i: bool(actions[i])):
        if moving:
            continue
        steps = list(span)
        first, end = steps[0], steps[-1]
        restart = end+1 if end+1 < len(rows) else None
        reverse = None
        if restart:
            for j in range(restart+1, min(restart+3, len(rows))):
                if not actions[j]:
                    break
                if abs(actions[j]-actions[restart]) == 4:
                    reverse = j
                    break
        runs.append(dict(first=first, last=end, length=len(steps),
                         seconds=round(sum(rows[i]["info"]["credited_dt"] for i in steps), 6),
                         restart=restart, reverse=reverse,
                         displacement=rows[restart]["info"]["displacement"] if restart else None))
    return runs


def stop_contact(raw):
    """Earliest predicted contact on the stationary path, per source, in six ticks."""
    _, curve = paths(raw)
    result = {}
    for k, gap in zip(("bullet", "enemy"), threat_gaps(raw, curve), strict=True):
        idx = np.flatnonzero(gap[0, 0] <= 0)
        result[k] = int(idx[0])+1 if idx.size else None
    return result


def audit(folder, model):
    rows = read_rows(folder / "det.jsonl")
    wire = verify_wire(folder / "det.wire.jsonl", rows)
    assert not wire["pending_events"]
    replay = replay_env(rows)
    monitor = StopMonitor(True)
    stopped = None
    try:
        x, info = replay.reset()
        assert info == dict(rows[0]["info"], reset_wait_s=0.)
        assert rows[0]["action"] is None and rows[0]["reward"] == 0 and not rows[0]["terminated"]
        frame_ok(rows[0]["raw"])
        np.testing.assert_array_equal(x, rows[0]["obs"])
        for step, row in enumerate(rows[1:], 1):
            frame_ok(row["raw"])
            a, v, lp = decision(model.bc, x[:, :16].copy(), True)
            assert a == row["action"]
            np.testing.assert_allclose([v, lp], [row["value"], row["logp"]], atol=1e-6, rtol=0)
            x, reward, done, trunc, info = replay.step(a)
            np.testing.assert_array_equal(x, row["obs"])
            assert info == row["info"] and reward == row["reward"] and 0 < info["dt"] <= .2
            assert done == row["terminated"] and not (trunc or row["truncated"])
            try:
                monitor(a, info)
            except RuntimeError as exc:
                assert step == len(rows)-1
                stopped = str(exc)
    finally:
        replay.close()
    model.check()
    stats = summarize(rows, "det", model)
    if stats["long_hits"] >= 2:
        stats["failed"].append("long_stop_damage")
    runs = stop_runs(rows)
    exits = [r for r in runs if r["restart"]]
    _, d = describe(rows)
    groups = counts(d)
    assert groups["late"]["held"] == stats["long_steps"]
    assert sum(r["length"] for r in runs) == int((d["action"] == 0).sum())
    alerts = [dict(step=int(i)+1, prior=int(d["age"][i]), action=int(d["action"][i]),
                   **stop_contact(rows[i]["raw"])) for i in np.flatnonzero((d["age"] >= 6) & d["risk"])]
    nearest, step = min((hypot(p["x"]-e["x"], p["y"]-e["y"]), i)
                        for i, row in enumerate(rows) for p in [row["raw"]["player"]]
                        for e in row["raw"]["room"]["enemies"])
    return dict(seed=SEED, sha256=model.digest, stats=stats, wire=wire, stopped=stopped,
                passed=not stats["failed"] and stopped is None and rows[-1]["terminated"],
                max_dt_ms=round(max(r["info"]["dt"] for r in rows[1:])*1000, 3),
                stops=int((d["action"] == 0).sum()), starts=len(exits),
                stop_seconds=round(sum(r["seconds"] for r in runs), 6),
                nearest_enemy=dict(step=step, center_distance=round(nearest, 5)),
                zero_displacement_moves=sum(r["action"] != 0 and r["info"]["displacement"] == 0
                                            for r in rows[1:]),
                starts_moved=sum(r["displacement"] > 0 for r in exits),
                reversals=[r["reverse"] for r in exits if r["reverse"]],
                groups=groups, alerts=alerts, runs=runs)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--capture", type=Path)
    group.add_argument("--verify", type=Path)
    group.add_argument("--report", type=Path)
    args = parser.parse_args()
    model = prepare()
    if args.capture:
        capture(args.capture, model)
    elif args.verify or args.report:
        result = audit(args.verify or args.report, model)
        path = REPORTS / "adr113-watch.json"
        if args.verify:
            assert json.loads(path.read_text(encoding="utf8")) == result
        else:
            save_json(path, result)
        print({k: v for k, v in result.items() if k != "runs"})
    else:
        print("Ready", model.digest)
