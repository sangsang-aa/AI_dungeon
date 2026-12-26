"""Single-pass live checks and offline re-verification. Stop at the first failure."""
import argparse
from collections import Counter
import json
from pathlib import Path

import numpy as np
import torch

if __package__:
    from .adr091_env import BLIND, DIR, PROBE, SEED
    from .adr096_horizon import Arena, HorizonArena, frozen, replay_env
    from .adr097_history import behavior
    from .adr099_sync import bounded_capture, traced_arena, verify_wire
else:
    from adr091_env import BLIND, DIR, PROBE, SEED
    from adr096_horizon import Arena, HorizonArena, frozen, replay_env
    from adr097_history import behavior
    from adr099_sync import bounded_capture, traced_arena, verify_wire

PATTERNS = dict(probe=PROBE, idle=[0], **BLIND)
MODES = (*PATTERNS, "det", "sampled")


def choose(model, mode, x, t):
    if mode in PATTERNS:
        pattern = PATTERNS[mode]
        return pattern[t % len(pattern)]
    return int(model.predict(x, deterministic=mode == "det")[0])


def frame_ok(raw, expected_enemy_guids=None):
    """ADR-136: default keeps legacy count==3; configured rosters check GUID multiset."""
    enemies = raw["room"]["enemies"]
    if expected_enemy_guids is None:
        if len(enemies) != 3:
            raise RuntimeError("Unexpected enemy or projectile count")
    else:
        expected = tuple(expected_enemy_guids)
        if not expected or Counter(str(e.get("guid", "")) for e in enemies) != Counter(expected):
            raise RuntimeError("Unexpected enemy roster")
    if raw["projectiles"]["enemy"] != len(raw["projectiles"]["items"]):
        raise RuntimeError("Unexpected enemy or projectile count")


def stop_damage(streak, action, loss):
    return streak + int(loss > 0) if action == 0 else 0


def failures(mode, record):
    if mode == "probe":
        return [] if (record["steps"] == len(PROBE) and record["reason"] == "running"
                      and record["min_onset"] > 0 and record["current_error"] < record["previous_error"]
                      ) else ["probe"]
    if mode in PATTERNS:
        result = [] if record["reason"] == "death" else ["blind_survival"]
        if mode == "corner" and record["pinned"] == 0:
            result.append("no_blockage")
        return result
    if record["reason"] == "running":
        return ["repeated_stop_hits"] if record["peak_stop_hits"] >= 2 else ["incomplete"]
    checks = dict(survival=record["reason"] == "timeout", changes=record["changes"] > 0,
                  repeated_stop_hits=record["peak_stop_hits"] < 2, dominance=record["dominant"] <= .8,
                  stuck=record["pinned"] <= .1, predictive=record["changed_without_risk"] > 0)
    return [k for k, ok in checks.items() if not ok]


def summarize(rows, mode, model, horizon=60.):
    data, _ = behavior(rows)
    info = rows[-1]["info"]
    seconds = horizon - info["remaining_s"]
    data.update(steps=len(rows)-1, reason=info["episode_reason"], seconds=round(seconds, 6),
                score=round(sum(r["reward"] for r in rows), 6),
                damage=sum(r["info"]["damage_taken"] for r in rows[1:]),
                reset_wait_s=rows[0]["info"]["reset_wait_s"], switches_s=round(data["changes"]/seconds, 4))
    streak = peak = 0
    for r in rows[1:]:
        streak = stop_damage(streak, r["action"], r["info"]["damage_taken"])
        peak = max(streak, peak)
    data["peak_stop_hits"] = peak
    if mode == "probe":
        onset, errors = [], []
        for before, row in zip(rows, rows[1:]):
            a, b = row["action"], before["action"] or 0
            if a == b:
                continue
            d = np.array([row["raw"]["player"][k] - before["raw"]["player"][k] for k in ("x", "y")])
            errors.append([np.linalg.norm(d - 7 * row["info"]["dt"] * DIR[u]) for u in (a, b)])
            if a:
                onset.append(float(d @ DIR[a]))
        assert len(onset) == 16
        current, previous = np.mean(errors, 0)
        data.update(min_onset=min(onset), current_error=float(current), previous_error=float(previous))
    if mode not in PATTERNS:
        states = np.array([r["obs"] for r in rows[:-1]], dtype=np.float32)
        orig = model.predict(states, deterministic=True)[0]
        states[:, :, :5] = 0
        data["changed_without_risk"] = int((orig != model.predict(states, deterministic=True)[0]).sum())
    data["failed"] = failures(mode, data)
    return data


def capture(folder, model, env):
    folder.mkdir(parents=True, exist_ok=False)
    conn = None
    for mode in MODES:
        torch.manual_seed(SEED + 1)
        step, a, streak = 0, None, 0
        rows = []
        try:
            with bounded_capture():
                for step in range(2001):
                    if step == 0:
                        x, info = env.reset()
                        reward, terminal, truncated = 0., False, False
                        if conn is None:
                            conn = env.env.base.client.sock
                    else:
                        a = choose(model, mode, x, step-1)
                        x, reward, terminal, truncated, info = env.step(a)
                    base = env.env.base
                    frame_ok(base.last_raw_obs)
                    assert base.client.sock is conn and not truncated
                    row = dict(action=a, seq=base.client.seq, raw=base.last_raw_obs,
                               reward=reward, obs=x.tolist(), info=info, terminated=terminal,
                               truncated=truncated)
                    rows.append(row)
                    if step and mode not in PATTERNS:
                        streak = stop_damage(streak, a, info["damage_taken"])
                        if streak >= 2:
                            break
                    if terminal or (mode == "probe" and step == len(PROBE)):
                        break
                else:
                    raise RuntimeError("Missing terminal")
            data = summarize(rows, mode, model)
            print(mode, data, flush=True)
            if data["failed"]:
                raise RuntimeError(f"{mode} failed: {data['failed']}")
        except Exception as exc:
            base = env.env.base
            error = dict(mode=mode, step=step, action=a, error=repr(exc),
                         requested=base.client.seq if base else None,
                         raw=base.last_raw_obs if base else None)
            (folder / "failure.json").write_text(json.dumps(error, indent=2), encoding="utf8")
            raise
        finally:
            env.env.base.client.save(folder / (mode + ".wire.jsonl"))
            with (folder / (mode + ".jsonl")).open("x", encoding="utf8") as f:
                for row in rows:
                    f.write(json.dumps(row, allow_nan=False) + "\n")


def verify(folder, model):
    result = {}
    for mode in MODES:
        path = folder / (mode + ".jsonl")
        if not path.exists():
            break
        with path.open(encoding="utf8") as f:
            rows = [json.loads(line) for line in f]
        if len(rows) < 2:
            break
        replay = replay_env(rows)
        torch.manual_seed(SEED + 1)
        x, info = replay.reset()
        assert rows[0]["action"] is None and not rows[0]["terminated"] and not rows[0]["truncated"]
        assert rows[0]["reward"] == 0. and rows[0]["info"]["reset_wait_s"] >= 0
        assert dict(rows[0]["info"], reset_wait_s=0.) == info
        np.testing.assert_array_equal(x, rows[0]["obs"])
        start = info["game_time"]
        total, damage, hp = 0., 0., 3.
        frame_ok(rows[0]["raw"])
        for i, row in enumerate(rows[1:], 1):
            frame_ok(row["raw"])
            a = choose(model, mode, x, i-1)
            assert a == row["action"]
            x, reward, done, trunc, info = replay.step(a)
            np.testing.assert_array_equal(x, row["obs"])
            assert row["info"] == info and row["reward"] == reward
            assert done == row["terminated"] and not (trunc or row["truncated"])
            dead = row["raw"]["events"]["death_count"] > rows[0]["raw"]["events"]["death_count"]
            after = row["raw"]["player"]["hp"]
            seconds = min(60., row["raw"]["time"] - start)
            damage += hp if dead else hp - after
            hp = after
            total += reward
            assert abs(total - (.1 * seconds - damage - 3 * dead)) < 1e-7
            assert done == (dead or seconds >= 60.) and (not done or i == len(rows)-1)
        replay.close()
        if mode == "probe" and len(rows)-1 < len(PROBE):
            break
        result[mode] = summarize(rows, mode, model)
        wire = folder / (mode + ".wire.jsonl")
        if wire.exists() or (folder / "probe.wire.jsonl").exists():
            result[mode]["wire"] = verify_wire(wire, rows)
            if result[mode]["wire"]["pending_events"]:
                result[mode]["failed"].append("unmatched_events")
        if result[mode]["failed"]:
            break
    passed = (len(result) == len(MODES) and not any(r["failed"] for r in result.values())
              and not (folder / "failure.json").exists())
    return dict(runs=result, failure_record=(folder / "failure.json").exists(), passed=passed)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires assertions")
    torch.set_num_threads(1)
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--capture", action="store_true")
    args = parser.parse_args()
    env = traced_arena() if args.capture else HorizonArena(Arena())
    model = frozen(env)
    try:
        if args.capture:
            capture(args.folder, model, env)
        result = verify(args.folder, model)
        print(json.dumps(result, indent=2, allow_nan=False))
        if not result["passed"]:
            raise SystemExit(1)
    finally:
        model.env.close()
