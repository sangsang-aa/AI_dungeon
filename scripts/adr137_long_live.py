"""ADR-137 stage 1 live short probe: 180s horizon and 2 Kin + 2 Red roster.

Uses the frozen 9x68 weight (obs68 train08) with the original sampling
distribution (deterministic decisions) and no training bonus. One episode per
roster (base = 3 Bullet Kin, red2 = 2 Bullet Kin + 2 red BulletShotgunMan) at
the 180-second horizon. Every frame verifies the strict GUID roster; every
episode is replayed offline through Wire (reset, actions, rewards, obs, clock,
180s truncation, reset cleanliness). No optimizer calls, no weight changes.
"""

from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import sys
import traceback

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))
if str(ROOT / "python") not in sys.path:
    sys.path.insert(0, str(ROOT / "python"))

if __package__:
    from . import adr135_coverage as coverage
    from . import adr135_ppo as joint
    from . import adr136_red_shotgun_live as prior
else:
    import adr135_coverage as coverage
    import adr135_ppo as joint
    import adr136_red_shotgun_live as prior

from etg_gym.env import BULLET_KIN_GUID, MIXED_ROSTER, RED_SHOTGUN_GUID  # noqa: E402
from etg_gym.outcome import LONG_HORIZON  # noqa: E402

p = joint.p
t = joint.t
SEED = p.SEED
OUT_ROOT = ROOT / "artifacts/adr137_long_pressure"
HORIZON = LONG_HORIZON
ROSTERS = {0: (BULLET_KIN_GUID,) * 3, 2: MIXED_ROSTER}
EPISODES = (("base", 0, SEED + 13700), ("red2", 2, SEED + 13701))
ROSTER_LOG_MARK = "[S1-D] roster mode=2"
MAX_BULLET_MATCH_TOL = 0.35


def write_json(path: Path, data) -> None:
    prior.write_json(path, data)


def check_dll():
    built = ROOT / "game/EtgGym/bin/Release/EtgGym.dll"
    deployed = prior.DEPLOYED_DLL
    if not deployed.exists():
        raise FileNotFoundError(f"Missing deployed DLL: {deployed}")
    dec = prior.sha256(deployed)
    bld = prior.sha256(built) if built.exists() else None
    if bld is not None and dec != bld:
        raise RuntimeError("Deployed DLL does not match freshly built EtgGym.dll")
    return dict(deployed_dll_sha256=dec, built_dll_sha256=bld)


def analyze_rows(rows, roster: int):
    """Read-only roster/horizon/projectile summary for one verified episode."""
    if not rows:
        raise ValueError("Empty episode")
    expected_guids = ROSTERS[roster]
    frames = len(rows)
    enemy_counts = set()
    roster_ok = True
    red_hp, red_pos = [], []
    proj, new_bullets = [], 0
    volley_sizes, volley_times = [], []
    prev_items, prev_time = [], None
    remaining, clocks = [], []
    for row in rows:
        raw = row["raw"]
        enemies = raw["room"]["enemies"]
        enemy_counts.add(len(enemies))
        actual = sorted(str(e.get("guid", "")) for e in enemies)
        if actual != sorted(expected_guids):
            roster_ok = False
        reds = [e for e in enemies if e.get("guid") == RED_SHOTGUN_GUID]
        if reds:
            red_hp.append([float(e["hp"]) for e in reds])
            red_pos.append([[float(e["x"]), float(e["y"])] for e in reds])
        items = raw["projectiles"]["items"]
        proj.append(len(items))
        info = row.get("info") or {}
        if "remaining_s" in info:
            remaining.append(float(info["remaining_s"]))
        obs = row.get("obs")
        if obs is not None:
            arr = np.asarray(obs)
            # 9x68 (landing) and 9x65 keep the HorizonArena clock at column 64.
            clocks.append(float(arr[0, 64]))
        if prev_time is not None and items:
            dt = float(raw["time"]) - prev_time
            new_this_step = []
            for b in items:
                is_old = any(
                    math.hypot(b["x"] - (pb["x"] + pb.get("vx", 0.0) * dt),
                               b["y"] - (pb["y"] + pb.get("vy", 0.0) * dt)) <= MAX_BULLET_MATCH_TOL
                    for pb in prev_items)
                if not is_old:
                    new_this_step.append(b)
            new_bullets += len(new_this_step)
            clusters = []
            for b in new_this_step:
                for c in clusters:
                    if math.hypot(b["x"] - c[0]["x"], b["y"] - c[0]["y"]) <= 0.25:
                        c.append(b)
                        break
                else:
                    clusters.append([b])
            for c in clusters:
                if len(c) >= 2:
                    volley_sizes.append(len(c))
                    volley_times.append(round(float(raw["time"]), 3))
        prev_items = items
        prev_time = float(raw["time"])
    duration = float(rows[-1]["raw"]["time"]) - float(rows[0]["raw"]["time"])
    clock_ok = bool(clocks) and all(
        0.0 <= c <= 1.0 + 1e-6 for c in clocks) and all(
        clocks[i + 1] <= clocks[i] + 1e-6 for i in range(len(clocks) - 1))
    return dict(
        frames=frames,
        enemy_count_values=sorted(enemy_counts),
        roster_guids_always_ok=roster_ok,
        red_count_per_frame=sorted({len(x) for x in red_hp}) if red_hp else [],
        red_hp_min=min(min(x) for x in red_hp) if red_hp else None,
        red_positions_first=red_pos[0] if red_pos else None,
        duration_s=round(duration, 3),
        projectile_mean=round(float(np.mean(proj)), 3) if proj else 0.0,
        projectile_max=max(proj) if proj else 0,
        new_bullets=new_bullets,
        new_bullets_per_s=round(new_bullets / duration, 3) if duration > 0 else None,
        shotgun_volley_clusters=len(volley_sizes),
        shotgun_volley_sizes=volley_sizes,
        shotgun_volley_times=volley_times,
        remaining_first=remaining[0] if remaining else None,
        remaining_last=remaining[-1] if remaining else None,
        remaining_min=min(remaining) if remaining else None,
        clock_first=clocks[0] if clocks else None,
        clock_last=clocks[-1] if clocks else None,
        clock_monotone_ok=clock_ok,
    )


def reset_summary(raw):
    p0 = raw["player"]
    return dict(hp=p0["hp"], max_hp=p0["max_hp"], invuln=p0["invuln"], rolling=p0["rolling"],
                enemy_guids=sorted(e.get("guid", "") for e in raw["room"]["enemies"]),
                projectile_count=raw["projectiles"]["count"],
                fixed=raw["room"]["fixed"], escape_count=raw["room"]["escape_count"])


def validate_episode(name, roster, seed, rows, stats, analysis):
    if len(rows) < 2:
        raise RuntimeError(f"{name}: episode too short")
    if not rows[-1]["terminated"] or rows[-1]["truncated"]:
        raise RuntimeError(f"{name}: episode did not terminate cleanly")
    reset = reset_summary(rows[0]["raw"])
    if (reset["hp"] != 3 or reset["max_hp"] != 3 or reset["invuln"] or reset["rolling"]
            or reset["projectile_count"] != 0 or not reset["fixed"] or reset["escape_count"]):
        raise RuntimeError(f"{name}: dirty reset {reset}")
    if reset["enemy_guids"] != sorted(ROSTERS[roster]):
        raise RuntimeError(f"{name}: reset roster mismatch {reset['enemy_guids']}")
    if not analysis["roster_guids_always_ok"] or analysis["enemy_count_values"] != [len(ROSTERS[roster])]:
        raise RuntimeError(f"{name}: roster changed during episode {analysis}")
    if not analysis["clock_monotone_ok"]:
        raise RuntimeError(f"{name}: clock not monotone in [0,1]")
    if stats["max_dt_ms"] > 200:
        raise RuntimeError(f"{name}: dt exceeded 200 ms")
    if not (stats["deterministic"] is True and stats["training"] is False
            and stats["bonus_enabled"] is False):
        raise RuntimeError(f"{name}: metadata mismatch")
    if stats["reason"] == "timeout":
        if abs(stats["seconds"] - HORIZON) > 1e-6:
            raise RuntimeError(f"{name}: timeout seconds {stats['seconds']}")
        if analysis["clock_last"] != 0.0 or analysis["remaining_last"] != 0.0:
            raise RuntimeError(f"{name}: clock did not reach 0 at horizon")
        if not (analysis["remaining_first"] == HORIZON and analysis["clock_first"] == 1.0):
            raise RuntimeError(f"{name}: reset clock not 1.0")
    elif stats["reason"] == "death":
        if stats["seconds"] > HORIZON + 1e-6:
            raise RuntimeError(f"{name}: death after horizon")
    else:
        raise RuntimeError(f"{name}: unexpected reason {stats['reason']}")
    return dict(episode=name, roster=roster, seed=seed, deterministic=True,
                steps=stats["steps"], reason=stats["reason"], seconds=stats["seconds"],
                damage=stats["damage"], starts=stats["starts"], effective=stats["effective"],
                roll_hits=stats["roll_hits"], contacts=stats["contacts"],
                max_dt_ms=stats["max_dt_ms"], reset_wait_s=stats.get("reset_wait_s"),
                reset=reset, analysis=analysis, replay_verified=True, wire_verified=True)


def run_episode(root: Path, name: str, roster: int, seed: int, model):
    rejected = []
    for attempt in range(4):
        folder = root / name / str(attempt)
        if not folder.exists():
            if attempt and not t.wait_ready(t.PERF_LOG, 90):
                raise TimeoutError("Need stable foreground game before retry")
            folder.mkdir(parents=True, exist_ok=False)
            print("Collecting", name, "roster", roster, attempt, flush=True)
            try:
                joint.capture(folder, name, model, seed, True, False, False,
                              roster=roster, horizon=HORIZON)
            except RuntimeError:
                if not (folder / "failure.json").exists():
                    raise
        if (folder / "failure.json").exists():
            reason = coverage.check_rejection(folder, name, model, seed, det=True, mix=False,
                                              bonus=False, roster=roster, horizon=HORIZON)
            rejected.append(dict(attempt=attempt, reason=reason))
            print("Rejected", name, attempt, reason, flush=True)
            if attempt == 3:
                raise RuntimeError(reason)
            continue
        stats, _ = joint.replay(folder, name, model, seed, True, False, False,
                                roster=roster, horizon=HORIZON)
        rows = p.read_rows(folder / (name + ".jsonl"))
        analysis = analyze_rows(rows, roster)
        summary = validate_episode(name, roster, seed, rows, stats, analysis)
        summary["attempt"] = attempt
        summary["rejected"] = rejected
        return folder, stats, summary
    raise RuntimeError("Retry limit reached")


def live(out_root=None):
    if not __debug__:
        raise RuntimeError("Assertions required")
    torch.set_num_threads(1)
    model, weight_sha, record, original = prior.frozen_model()
    dll = check_dll()
    root = out_root or OUT_ROOT / ("stage1_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    root.mkdir(parents=True, exist_ok=False)
    with prior.exclusive(root):
        print("Waiting for foreground fixed-room pause", flush=True)
        if not t.wait_ready(t.PERF_LOG, 120):
            raise TimeoutError("Foreground plugin pause required")
        log_before = prior.plugin_log_text()
        mark_before = prior.count_plugin_marks(log_before, ROSTER_LOG_MARK)
        setup = dict(
            adr=137, stage=1, horizon=HORIZON, rosters={str(k): list(v) for k, v in ROSTERS.items()},
            weight=str(prior.WEIGHT.relative_to(ROOT)).replace("\\", "/"),
            weight_sha256=weight_sha, weight_num_timesteps=int(model.num_timesteps),
            bonus_enabled=False, dll=dll,
            episodes=[[n, r, s] for n, r, s in EPISODES],
        )
        write_json(root / "setup.json", setup)
        results = {}
        try:
            for name, roster, seed in EPISODES:
                print("Episode", name, "roster", roster, seed, flush=True)
                folder, stats, summary = run_episode(root, name, roster, seed, model)
                results[name] = dict(stats=stats, summary=summary)
                write_json(root / (name + ".json"), summary)
                print(name, summary["reason"], summary["seconds"], "dmg", summary["damage"],
                      "volleys", summary["analysis"]["shotgun_volley_clusters"],
                      "rejected", len(summary["rejected"]), flush=True)
            untouched = all(torch.equal(original[k], v)
                            for k, v in model.policy.state_dict().items())
            if not untouched:
                raise RuntimeError("Frozen policy weights changed during probe")
            log_after = prior.plugin_log_text()
            mark_after = prior.count_plugin_marks(log_after, ROSTER_LOG_MARK)
            integrity = all(r["summary"]["replay_verified"] and r["summary"]["wire_verified"]
                            and r["summary"]["analysis"]["roster_guids_always_ok"]
                            for r in results.values())
            red2_fired = results["red2"]["summary"]["analysis"]["shotgun_volley_clusters"] > 0
            horizon_ok = all(
                (r["summary"]["reason"] == "timeout" and r["summary"]["seconds"] == HORIZON)
                or r["summary"]["reason"] == "death" for r in results.values())
            timeout_seen = any(r["summary"]["reason"] == "timeout" for r in results.values())
            report = dict(
                stage=1, horizon=HORIZON, episodes=results, weights_unchanged=True,
                rejected_total=sum(len(r["summary"]["rejected"]) for r in results.values()),
                plugin_roster2_log_delta=mark_after - mark_before,
                red2_enemy_fired=red2_fired,
                replay_and_wire_verified=integrity,
                horizon_180_timeout_seen=timeout_seen,
                passed=bool(integrity and red2_fired and mark_after > mark_before and horizon_ok),
                dll=dll,
            )
            write_json(root / "report.json", report)
            print("passed", report["passed"], "red2_fired", red2_fired,
                  "roster2_log_delta", report["plugin_roster2_log_delta"],
                  "timeout_seen", timeout_seen, flush=True)
            return root, report
        except Exception:
            write_json(root / "interruption.json", dict(error=traceback.format_exc()))
            raise


def verify(root: Path):
    """Offline re-verification of a live stage 1 directory (no game/TCP)."""
    torch.set_num_threads(1)
    setup = p.load(root / "setup.json")
    saved_report = p.load(root / "report.json")
    model, weight_sha, _, original = prior.frozen_model()
    assert weight_sha == setup["weight_sha256"]
    assert setup["horizon"] == HORIZON
    recomputed = {}
    for name, roster, seed in EPISODES:
        saved = p.load(root / (name + ".json"))
        folder = root / name / str(saved.get("attempt", 0))
        stats, _ = joint.replay(folder, name, model, seed, True, False, False,
                                roster=roster, horizon=HORIZON)
        rows = p.read_rows(folder / (name + ".jsonl"))
        analysis = analyze_rows(rows, roster)
        summary = validate_episode(name, roster, seed, rows, stats, analysis)
        summary["attempt"] = saved.get("attempt", 0)
        summary["rejected"] = saved.get("rejected", [])
        for key in ("episode", "roster", "seed", "deterministic", "steps", "reason", "seconds",
                    "damage", "starts", "effective", "roll_hits", "contacts", "max_dt_ms",
                    "reset", "analysis", "attempt", "rejected"):
            assert summary[key] == saved[key], (name, key, summary[key], saved[key])
        recomputed[name] = summary
    assert all(torch.equal(original[k], v) for k, v in model.policy.state_dict().items())
    assert saved_report["passed"] is True
    assert saved_report["replay_and_wire_verified"] is True
    assert saved_report["red2_enemy_fired"] is True
    print("verify OK:", root)
    return recomputed


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, nargs="?")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.verify:
        if args.root is None:
            parser.error("--verify requires a directory")
        verify(args.root)
    else:
        live(args.out)
