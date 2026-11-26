r"""S3-A acceptance (ADR-034): 15Hz decisions, dt reward, 2D actions.

Modes
-----
offline : pure wrapper/reward assertions, no game (default)
live    : one 60s episode on the prepared 1-1 arena; 810-900 steps, 15+-1.5Hz
baseline: N random-policy episodes with the new dt reward (10 by default)
soak    : long TCP soak (600s by default), 0 reconnects / no >5s obs stall

Run (game must already be in 1-1 with F4 layout for non-offline modes):

    .venv\Scripts\python.exe .\scripts\s3_acceptance.py --mode offline
    .venv\Scripts\python.exe .\scripts\s3_acceptance.py --mode live --duration 60 \
        --out artifacts/s3_acceptance_live.json
    .venv\Scripts\python.exe .\scripts\s3_acceptance.py --mode baseline --episodes 10
    .venv\Scripts\python.exe .\scripts\s3_acceptance.py --mode soak --duration 600

Evidence JSON is always written (artifacts is gitignored).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import gymnasium as gym
import numpy as np
from gymnasium import spaces

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "scripts"))

from etg_gym.env import (  # noqa: E402
    DT_CAP,
    NEAR_MISS_WEIGHT,
    EtgGymEnv,
    compute_dt_reward,
)
from etg_gym.wrappers import DemoAActionWrapper, TelemetryWrapper  # noqa: E402
from p1_live_wrap import DEFAULT_LOG, classify_log_line, tail_log  # noqa: E402

RE_PAUSED = re.compile(r"paused=(True|False)")
RE_TS = re.compile(r"\bts=([\d.]+)")


class _DummyEnv(gym.Env):
    """Minimal env so the action wrapper can be exercised without a game."""

    def __init__(self) -> None:
        super().__init__()
        self.action_space = spaces.MultiDiscrete([9, 16, 2, 2, 2, 2])
        self.observation_space = spaces.Box(
            low=0.0, high=1.0, shape=(1,), dtype=np.float32
        )

    def reset(self, **kwargs):
        return np.zeros(1, dtype=np.float32), {}

    def step(self, action):
        return np.zeros(1, dtype=np.float32), 0.0, False, False, {}


def check_rewards() -> dict:
    """Pure-function assertions for the frozen dt reward (1.5-A)."""
    # 15 decisions at 1/15 game-second -> ~1.0 reward per game second.
    total = 0.0
    cap_hits = 0
    prev = 0.0
    for i in range(1, 16):
        now = i / 15.0
        reward, dt, clipped, _ = compute_dt_reward(now, prev, 10.0, 10.0, 0)
        total += reward
        cap_hits += int(clipped)
        assert abs(dt - 1.0 / 15.0) < 1e-9, (i, dt)
        prev = now
    assert abs(total - 1.0) < 1e-9, total
    assert cap_hits == 0, cap_hits

    # A 300ms gap is capped at 200ms and reported as clipped.
    reward_cap, dt_cap, clipped_cap, _ = compute_dt_reward(0.3, 0.0, 10.0, 10.0, 0)
    assert abs(dt_cap - DT_CAP) < 1e-9 and clipped_cap, (dt_cap, clipped_cap)
    assert abs(reward_cap - DT_CAP) < 1e-9

    # Death (-10) plus 10 HP damage -> -20, clipped at -12.
    reward_low, _, _, damage_low = compute_dt_reward(0.0667, 0.0, 0.0, 10.0, 1)
    assert damage_low == 10.0 and reward_low == -12.0, (reward_low, damage_low)
    # Synthetic negative death_delta exercises the upper clip boundary.
    reward_high, _, _, _ = compute_dt_reward(0.2, 0.0, 10.0, 10.0, -1)
    assert reward_high == 2.0, reward_high

    # near_miss is off for the S3-A baseline, regardless of payload count.
    r0, *_ = compute_dt_reward(0.0667, 0.0, 10.0, 10.0, 0, near_miss=0)
    r1, *_ = compute_dt_reward(0.0667, 0.0, 10.0, 10.0, 0, near_miss=100)
    assert r0 == r1 and NEAR_MISS_WEIGHT == 0.0, (r0, r1)

    return {
        "reward_15_steps_sum": round(total, 6),
        "cap_s": DT_CAP,
        "cap_clipped": bool(clipped_cap),
        "clip_low": reward_low,
        "clip_high": reward_high,
        "near_miss_weight": NEAR_MISS_WEIGHT,
    }


def check_actions() -> dict:
    """Frozen 2D -> 6D mapping table (S3 review B8)."""
    wrapper = DemoAActionWrapper(_DummyEnv())
    assert isinstance(wrapper.action_space, spaces.MultiDiscrete)
    assert list(wrapper.action_space.nvec) == [9, 2]

    cases = {
        (0, 0): [0, 0, 0, 0, 0, 0],
        (3, 0): [3, 0, 0, 0, 0, 0],
        (0, 1): [3, 0, 0, 1, 0, 0],   # roll fallback = Dir8 right, aim stays 0
        (8, 1): [8, 0, 0, 1, 0, 0],   # explicit move wins over the fallback
    }
    mapped = {}
    for act, expected in cases.items():
        got = wrapper.action(np.asarray(act, dtype=np.int64))
        assert got.shape == (6,) and got.dtype == np.int64, (act, got)
        assert got.tolist() == expected, (act, got.tolist(), expected)
        assert bool(wrapper.env.action_space.contains(got)), got.tolist()
        assert got[2] == 0 and got[4] == 0 and got[5] == 0, got.tolist()
        mapped[str(act)] = expected

    sampled = wrapper.action(wrapper.action_space.sample())
    assert sampled.shape == (6,) and sampled.dtype == np.int64
    return {"action_space": [9, 2], "mapping": mapped, "sample_6d": sampled.tolist()}


def run_offline() -> dict:
    actions = check_actions()
    rewards = check_rewards()
    return {
        "mode": "offline",
        "offline_pass": True,
        "checks": {"action_mapping": True, "dt_reward": True},
        "actions": actions,
        "rewards": rewards,
    }


def make_env(args) -> TelemetryWrapper:
    base = EtgGymEnv(host=args.host, port=args.port)
    wrapped = DemoAActionWrapper(base)
    # Telemetry stays disabled by default: P2 console may own UDP 8767.
    return TelemetryWrapper(wrapped)


def log_evidence(path: Path, offset: int, expected_ts: float) -> dict:
    lines, _ = tail_log(path, offset)
    paused_n = paused_true = ts_n = ts_bad = transient_paused = transient_ts = 0
    for line in lines:
        kind = classify_log_line(line)
        if kind == "other":
            continue
        pm = RE_PAUSED.search(line)
        tm = RE_TS.search(line)
        is_paused = bool(pm and pm.group(1) == "True")
        bad_ts = False
        if tm:
            try:
                bad_ts = abs(float(tm.group(1)) - expected_ts) > 0.01
            except ValueError:
                bad_ts = True
        if kind == "transient":
            transient_paused += int(is_paused)
            transient_ts += int(bad_ts)
            continue
        if pm:
            paused_n += 1
            paused_true += int(is_paused)
        if tm:
            ts_n += 1
            ts_bad += int(bad_ts)
    return {
        "steady_samples": paused_n + ts_n,
        "steady_paused_true": paused_true,
        "steady_ts_bad": ts_bad,
        "paused_ok": paused_true == 0,
        "ts_ok": ts_bad == 0,
        "transient_paused_true": transient_paused,
        "transient_ts_bad": transient_ts,
        "expected_ts": expected_ts,
    }


def random_2d(rng: np.random.Generator) -> np.ndarray:
    move = int(rng.integers(0, 9))
    roll = 1 if rng.random() < 0.08 else 0
    return np.asarray([move, roll], dtype=np.int64)


def run_live(args) -> dict:
    rng = np.random.default_rng(args.seed)
    log_offset = args.log.stat().st_size if args.log.exists() else 0
    env = make_env(args)
    steps = 0
    reconnects = 0
    dt_clipped_steps = 0
    last_step_at = 0.0
    max_gap = 0.0
    # Accumulate per-step dt (scaled game seconds) instead of differencing
    # game_time endpoints: every soft reset rewrites game_time's origin, so
    # game_end - game_start only measures the final episode (CHANGELOG-2).
    total_game_seconds = 0.0
    try:
        _, info = env.reset()
        t0 = time.perf_counter()
        last_step_at = t0
        while time.perf_counter() - t0 < args.duration:
            try:
                _, _, terminated, truncated, info = env.step(random_2d(rng))
            except RuntimeError:
                reconnects += 1
                try:
                    env.reset()
                except RuntimeError:
                    break
                continue
            steps += 1
            dt_clipped_steps = max(dt_clipped_steps, int(info.get("dt_clipped_steps", 0)))
            total_game_seconds += float(info.get("dt", 0.0))
            now = time.perf_counter()
            max_gap = max(max_gap, now - last_step_at)
            last_step_at = now
            if terminated or truncated:
                try:
                    _, info = env.reset()
                except RuntimeError:
                    break
        elapsed = time.perf_counter() - t0
    finally:
        env.close()

    # ADR-037: 15Hz is a scaled-game-time decision clock, so both gates must
    # use accumulated game seconds. Wall-clock hz stays as an information field
    # only; under Timescale=2 it roughly doubles and used to false-fail live.
    hz = steps / max(elapsed, 1e-6)
    game_seconds = max(total_game_seconds, 1e-6)
    hz_scaled = steps / game_seconds
    expected = 15.0 * game_seconds
    expected_wall = 15.0 * args.duration
    step_ok = 0.9 * expected <= steps <= 1.0 * expected
    hz_ok = 13.5 <= hz_scaled <= 16.5
    nonfinite = int(getattr(env, "nonfinite_obs_fields", 0) or 0)
    logs = log_evidence(args.log, log_offset, args.timescale)
    result = {
        "mode": "live",
        "duration_s": round(elapsed, 2),
        "steps": steps,
        "expected_steps": [round(0.9 * expected), round(expected)],
        "hz": round(hz, 3),
        "hz_scaled": round(hz_scaled, 3),
        "expected_steps_wall": [round(0.9 * expected_wall), round(expected_wall)],
        "step_ok": bool(step_ok),
        "hz_ok": bool(hz_ok),
        "game_seconds": round(total_game_seconds, 2),
        "dt_clipped_steps": dt_clipped_steps,
        "reconnects": reconnects,
        "max_step_gap_s": round(max_gap, 3),
        "nonfinite_obs_fields": nonfinite,
        "action_space": [9, 2],
        "log": logs,
    }
    result["pass"] = bool(
        step_ok and hz_ok and dt_clipped_steps == 0 and reconnects == 0
        and nonfinite == 0 and logs["paused_ok"] and logs["ts_ok"]
    )
    return result


def run_baseline(args) -> dict:
    rng = np.random.default_rng(args.seed)
    env = make_env(args)
    episodes = []
    reconnects = 0
    try:
        for _ in range(args.episodes):
            try:
                _, info = env.reset()
            except RuntimeError:
                reconnects += 1
                break
            start = float(info.get("game_time", 0.0))
            total = 0.0
            damage = 0.0
            deaths = 0
            steps = 0
            while True:
                try:
                    _, reward, terminated, truncated, info = env.step(random_2d(rng))
                except RuntimeError:
                    reconnects += 1
                    terminated = True
                    break
                total += float(reward)
                damage += float(info.get("damage_taken", 0.0))
                deaths += int(info.get("death_delta", 0))
                steps += 1
                if terminated or truncated:
                    break
            survival = min(float(info.get("game_time", start)) - start, 60.0)
            episodes.append(
                {
                    "steps": steps,
                    "reward": round(total, 3),
                    "survival_s": round(survival, 3),
                    "damage": round(damage, 3),
                    "deaths": deaths,
                }
            )
    finally:
        env.close()

    def mean(key: str) -> float:
        return round(sum(e[key] for e in episodes) / max(len(episodes), 1), 3)

    mean_steps = mean("steps")
    mean_reward = mean("reward")
    # CHANGELOG-2: mean_steps = decision frequency x survival time, so it is
    # not a valid frequency gate (the frozen 250-350 assumed ~20s survival but
    # the no-shoot 2D random policy only survives ~17.4s). Judge frequency by
    # mean per-episode steps/survival_s instead; keep mean_steps informational.
    hz_values = [
        e["steps"] / e["survival_s"]
        for e in episodes if e["survival_s"] > 0.0
    ]
    mean_hz = round(sum(hz_values) / max(len(hz_values), 1), 3)
    expected_reward = round(mean("survival_s") - mean("damage") - 10.0 * mean("deaths"), 3)
    result = {
        "mode": "baseline",
        "episodes": episodes,
        "mean_steps": mean_steps,
        "mean_hz": mean_hz,
        "mean_reward": mean_reward,
        "mean_survival_s": mean("survival_s"),
        "mean_damage": mean("damage"),
        "mean_deaths": mean("deaths"),
        "expected_reward": expected_reward,
        "reward_matches": abs(mean_reward - expected_reward) <= 0.5,
        "hz_ok": 13.5 <= mean_hz <= 16.5,
        "steps_ok": 250.0 <= mean_steps <= 350.0,  # informational only (CHANGELOG-2)
        "reconnects": reconnects,
    }
    result["pass"] = bool(
        len(episodes) == args.episodes and result["hz_ok"]
        and result["reward_matches"] and reconnects == 0
    )
    return result


def run_soak(args) -> dict:
    live = run_live(args)
    live["mode"] = "soak"
    live["soak_pass"] = bool(
        live["steps"] > 0 and live["reconnects"] == 0
        and live["max_step_gap_s"] <= 5.0
        and live["nonfinite_obs_fields"] == 0
        and live["log"]["paused_ok"] and live["log"]["ts_ok"]
    )
    live["pass"] = live["soak_pass"]
    return live


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--mode", choices=("offline", "live", "baseline", "soak"),
                    default="offline")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--seed", type=int, default=20261108)
    ap.add_argument("--duration", type=float, default=None,
                    help="live=60, soak=600 by default")
    ap.add_argument("--episodes", type=int, default=10, help="baseline episodes")
    ap.add_argument("--timescale", type=float, default=1.0,
                    help="expected steady-state Time.timeScale from cfg")
    ap.add_argument("--log", type=Path, default=DEFAULT_LOG,
                    help="BepInEx log for paused/ts steady-state evidence")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()
    if args.duration is None:
        args.duration = 600.0 if args.mode == "soak" else 60.0

    if args.mode == "offline":
        result = run_offline()
    elif args.mode == "live":
        result = run_live(args)
    elif args.mode == "baseline":
        result = run_baseline(args)
    else:
        result = run_soak(args)

    text = json.dumps(result, indent=2, ensure_ascii=False)
    print(text)
    out = args.out or (ROOT / "artifacts" / f"s3_acceptance_{args.mode}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"[out] wrote {out}")
    return 0 if result.get("pass", result.get("offline_pass", False)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
