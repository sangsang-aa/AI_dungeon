"""ADR-136 stage 1 live short probe: red shotgun roster with frozen 9x68 policy.

Live capture uses the same TraceClient/Wire format as ADR-100+ so every saved
episode can be replayed offline step by step (env reset, strict four-enemy
roster, actions, rewards, observations, wire messages, policy decisions).

No optimizer calls, no training bonus (evaluation-style), no weight changes.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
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
else:
    import adr135_coverage as coverage
    import adr135_ppo as joint

from etg_gym.directed import LandingPolicy  # noqa: E402
from etg_gym.env import (  # noqa: E402
    BULLET_KIN_GUID,
    RED_SHOTGUN_GUID,
    RED_SHOTGUN_ROSTER,
)

p = joint.p
t = joint.t
SEED = p.SEED
OUT_ROOT = ROOT / "artifacts/adr136_red_shotgun"
WEIGHT_RECORD = ROOT / "artifacts/adr135_short/20261224_pair8/obs68/train08.json"
WEIGHT = ROOT / "artifacts/adr135_short/20261224_pair8/obs68/train08.zip"
BUILT_DLL = ROOT / "game/EtgGym/bin/Release/EtgGym.dll"
DEPLOYED_DLL = Path(r"D:\steam\steamapps\common\Enter the Gungeon\BepInEx\plugins\EtgGym\EtgGym.dll")
PLUGIN_CFG = Path(r"D:\steam\steamapps\common\Enter the Gungeon\BepInEx\config\com.etggym.demo.cfg")
PLUGIN_LOG = Path(r"D:\steam\steamapps\common\Enter the Gungeon\BepInEx\LogOutput.log")
RED_SPAWN_MARK = "[S1-A] enemy#4 RED guid=" + RED_SHOTGUN_GUID
RED_CFG_MARK = "red shotgun enemy=True"
MAX_BULLET_MATCH_TOL = 0.35
MAX_SPAWN_DIST = 1.5
EPISODES = (("det1", SEED + 13600, True), ("sample1", SEED + 13601, False))


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                   encoding="utf8")
    tmp.replace(path)


@contextmanager
def exclusive(root: Path):
    if sys.platform != "win32":
        yield
        return
    import msvcrt
    with (root / "run.lock").open("a+b") as f:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def frozen_model():
    """Load the fixed 9x68 short-run weight (obs68 train08) and verify its digest."""
    if not WEIGHT.exists() or not WEIGHT_RECORD.exists():
        raise FileNotFoundError(f"Missing frozen weight or record: {WEIGHT}")
    record = p.load(WEIGHT_RECORD)
    digest = sha256(WEIGHT)
    if digest != record["sha256"]:
        raise RuntimeError("Frozen weight sha256 does not match train08.json")
    model = p.PPO.load(WEIGHT, device="cpu")
    if not isinstance(model.policy, LandingPolicy):
        raise RuntimeError("Expected a 9x68 LandingPolicy checkpoint")
    if model.num_timesteps <= 0:
        raise RuntimeError("Expected a trained checkpoint")
    model.policy.requires_grad_(False)
    model.policy.set_training_mode(False)
    original = {k: v.clone() for k, v in model.policy.state_dict().items()}
    return model, digest, record, original


def check_config():
    """Require the deployed DLL/config to enable the red shotgun enemy."""
    if not PLUGIN_CFG.exists():
        raise FileNotFoundError(f"Missing plugin config: {PLUGIN_CFG}")
    cfg_text = PLUGIN_CFG.read_text(encoding="utf8", errors="replace")
    enabled = None
    for line in cfg_text.splitlines():
        if line.strip().lower().startswith("redshotgunenemy"):
            enabled = line.split("=", 1)[1].strip().lower() if "=" in line else ""
    if enabled != "true":
        raise RuntimeError("RedShotgunEnemy must be true in com.etggym.demo.cfg before stage 1")
    if not DEPLOYED_DLL.exists():
        raise FileNotFoundError(f"Missing deployed DLL: {DEPLOYED_DLL}")
    deployed = sha256(DEPLOYED_DLL)
    built = sha256(BUILT_DLL) if BUILT_DLL.exists() else None
    if built is not None and deployed != built:
        raise RuntimeError("Deployed DLL does not match freshly built EtgGym.dll")
    return dict(config_enabled=True, deployed_dll_sha256=deployed, built_dll_sha256=built)


def count_plugin_marks(text: str, mark: str) -> int:
    return text.count(mark)


def plugin_log_text() -> str:
    if not PLUGIN_LOG.exists():
        return ""
    return PLUGIN_LOG.read_text(encoding="utf8", errors="replace")


def analyze_rows(rows):
    """Read-only red-enemy analysis for one verified episode.

    Bullet Kin fire single bullets; the red BulletShotgunMan fires a 5-bullet
    fan from one spawn point in the same decision step. Multi-bullet clusters
    are therefore the shooter-specific evidence for red-enemy firing. Single
    new bullets are also attributed to the nearest enemy as a heuristic.
    """
    if not rows:
        raise ValueError("Empty episode")
    frames = len(rows)
    enemy_counts = set()
    red_hp, red_pos = [], []
    projectile_frames = projectile_max = projectile_seen = 0
    attributed = {BULLET_KIN_GUID: 0, RED_SHOTGUN_GUID: 0, "unknown": 0}
    new_bullets = unmatched_new = 0
    max_volley = {BULLET_KIN_GUID: 0, RED_SHOTGUN_GUID: 0, "unknown": 0}
    volley_sizes, volley_times = [], []
    prev_items = []
    prev_time = None
    for row in rows:
        raw = row["raw"]
        enemies = raw["room"]["enemies"]
        enemy_counts.add(len(enemies))
        red = [e for e in enemies if e.get("guid") == RED_SHOTGUN_GUID]
        if red:
            red_hp.append(float(red[0]["hp"]))
            red_pos.append([float(red[0]["x"]), float(red[0]["y"])])
        items = raw["projectiles"]["items"]
        if items:
            projectile_frames += 1
            projectile_seen += len(items)
            projectile_max = max(projectile_max, len(items))
        step_counts = {BULLET_KIN_GUID: 0, RED_SHOTGUN_GUID: 0, "unknown": 0}
        if prev_time is not None and items:
            dt = float(raw["time"]) - prev_time
            new_this_step = []
            for b in items:
                is_old = any(
                    math.hypot(b["x"] - (pb["x"] + pb.get("vx", 0.0) * dt),
                               b["y"] - (pb["y"] + pb.get("vy", 0.0) * dt)) <= MAX_BULLET_MATCH_TOL
                    for pb in prev_items
                )
                if is_old:
                    continue
                new_this_step.append(b)
                new_bullets += 1
                nearest, dist = None, None
                for e in enemies:
                    d = math.hypot(b["x"] - e["x"], b["y"] - e["y"])
                    if dist is None or d < dist:
                        nearest, dist = e, d
                if nearest is None or dist > MAX_SPAWN_DIST:
                    unmatched_new += 1
                    attributed["unknown"] += 1
                    step_counts["unknown"] += 1
                else:
                    guid = nearest["guid"] if nearest["guid"] in attributed else "unknown"
                    attributed[guid] += 1
                    step_counts[guid] += 1
            # Cluster simultaneous new bullets by identical spawn point.
            clusters = []
            for b in new_this_step:
                for cluster in clusters:
                    if math.hypot(b["x"] - cluster[0]["x"], b["y"] - cluster[0]["y"]) <= 0.25:
                        cluster.append(b)
                        break
                else:
                    clusters.append([b])
            for cluster in clusters:
                if len(cluster) >= 2:
                    volley_sizes.append(len(cluster))
                    volley_times.append(round(float(raw["time"]), 3))
            for key in step_counts:
                max_volley[key] = max(max_volley[key], step_counts[key])
        prev_items = items
        prev_time = float(raw["time"])
    return dict(
        frames=frames,
        enemy_count_values=sorted(enemy_counts),
        red_always_present=bool(red_hp) and len(red_hp) == frames,
        red_hp_initial=red_hp[0] if red_hp else None,
        red_hp_min=min(red_hp) if red_hp else None,
        red_damaged=bool(red_hp) and min(red_hp) < red_hp[0],
        red_position_mean=([round(float(np.mean([q[i] for q in red_pos])), 4) for i in (0, 1)]
                           if red_pos else None),
        projectile_frames=projectile_frames,
        projectile_max=projectile_max,
        projectile_seen_total=projectile_seen,
        new_bullets=new_bullets,
        unmatched_new_bullets=unmatched_new,
        attributed_new_bullets=attributed,
        max_volley_per_step=max_volley,
        shotgun_volleys=len(volley_sizes),
        shotgun_volley_sizes=volley_sizes,
        shotgun_volley_times=volley_times,
    )


def reset_summary(raw):
    p0 = raw["player"]
    return dict(hp=p0["hp"], max_hp=p0["max_hp"], invuln=p0["invuln"], rolling=p0["rolling"],
                enemy_guids=sorted(e.get("guid", "") for e in raw["room"]["enemies"]),
                projectile_count=raw["projectiles"]["count"],
                fixed=raw["room"]["fixed"], escape_count=raw["room"]["escape_count"])


def run_episode(root: Path, name: str, seed: int, det: bool, model):
    """Capture one episode; isolate and verify stale/gap rejections, then retry."""
    rejected = []
    for attempt in range(4):
        folder = root / name / str(attempt)
        if not folder.exists():
            if attempt and not t.wait_ready(t.PERF_LOG, 90):
                raise TimeoutError("Need stable foreground game before retry")
            folder.mkdir(parents=True, exist_ok=False)
            print("Collecting", name, attempt, flush=True)
            try:
                joint.capture(folder, name, model, seed, det, False, False, red_shotgun=True)
            except RuntimeError:
                if not (folder / "failure.json").exists():
                    raise
        if (folder / "failure.json").exists():
            reason = coverage.check_rejection(folder, name, model, seed, det=det, mix=False,
                                              bonus=False, red_shotgun=True)
            rejected.append(dict(attempt=attempt, reason=reason))
            print("Rejected", name, attempt, reason, flush=True)
            if attempt == 3:
                raise RuntimeError(reason)
            continue
        stats, _ = joint.replay(folder, name, model, seed, det, False, False, red_shotgun=True)
        rows = p.read_rows(folder / (name + ".jsonl"))
        analysis = analyze_rows(rows)
        summary = validate_episode(name, seed, det, rows, stats, analysis)
        summary["attempt"] = attempt
        summary["rejected"] = rejected
        return folder, stats, summary
    raise RuntimeError("Retry limit reached")


def validate_episode(name, seed, det, rows, stats, analysis):
    """Strict post-capture assertions; any mismatch aborts the probe."""
    if len(rows) < 2:
        raise RuntimeError(f"{name}: episode too short")
    if not rows[-1]["terminated"] or rows[-1]["truncated"]:
        raise RuntimeError(f"{name}: episode did not terminate cleanly")
    reset = reset_summary(rows[0]["raw"])
    if (reset["hp"] != 3 or reset["max_hp"] != 3 or reset["invuln"] or reset["rolling"]
            or reset["projectile_count"] != 0 or not reset["fixed"] or reset["escape_count"]):
        raise RuntimeError(f"{name}: dirty reset {reset}")
    if reset["enemy_guids"] != sorted(RED_SHOTGUN_ROSTER):
        raise RuntimeError(f"{name}: reset roster mismatch {reset['enemy_guids']}")
    if analysis["enemy_count_values"] != [4] or not analysis["red_always_present"]:
        raise RuntimeError(f"{name}: enemy roster changed during episode {analysis}")
    if stats["max_dt_ms"] > 200:
        raise RuntimeError(f"{name}: dt exceeded 200 ms")
    if not (stats["deterministic"] == det and stats["training"] is False
            and stats["bonus_enabled"] is False):
        raise RuntimeError(f"{name}: metadata mismatch")
    return dict(episode=name, seed=seed, deterministic=det, steps=stats["steps"],
                reason=stats["reason"], seconds=stats["seconds"], damage=stats["damage"],
                starts=stats["starts"], effective=stats["effective"], roll_hits=stats["roll_hits"],
                contacts=stats["contacts"], max_dt_ms=stats["max_dt_ms"],
                reset_wait_s=stats.get("reset_wait_s"), reset=reset,
                red_analysis=analysis,
                replay_verified=True, wire_verified=True)


def live(out_root=None):
    if not __debug__:
        raise RuntimeError("Assertions required")
    torch.set_num_threads(1)
    model, weight_sha, record, original = frozen_model()
    config = check_config()
    root = out_root or OUT_ROOT / ("stage1_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    root.mkdir(parents=True, exist_ok=False)
    with exclusive(root):
        print("Waiting for foreground fixed-room pause", flush=True)
        if not t.wait_ready(t.PERF_LOG, 120):
            raise TimeoutError("Foreground plugin pause required")
        log_before = plugin_log_text()
        before_marks = count_plugin_marks(log_before, RED_SPAWN_MARK)
        setup = dict(
            adr=136, stage=1, roster=list(RED_SHOTGUN_ROSTER),
            red_shotgun_guid=RED_SHOTGUN_GUID, bullet_kin_guid=BULLET_KIN_GUID,
            weight=str(WEIGHT.relative_to(ROOT)).replace("\\", "/"), weight_sha256=weight_sha,
            weight_record=str(WEIGHT_RECORD.relative_to(ROOT)).replace("\\", "/"),
            weight_num_timesteps=int(model.num_timesteps),
            weight_source_seed=record.get("seed"), weight_training=record.get("training"),
            bonus_enabled=False, red_shotgun=True,
            episodes=[[n, s, d] for n, s, d in EPISODES],
            config=config,
        )
        write_json(root / "setup.json", setup)
        results = {}
        try:
            for name, seed, det in EPISODES:
                print("Episode", name, seed, "det" if det else "sampled", flush=True)
                folder, stats, summary = run_episode(root, name, seed, det, model)
                results[name] = dict(stats=stats, summary=summary)
                write_json(root / (name + ".json"), summary)
                print(name, summary["reason"], summary["seconds"], "dmg", summary["damage"],
                      "red_bullets", summary["red_analysis"]["attributed_new_bullets"][RED_SHOTGUN_GUID],
                      "rejected", len(summary["rejected"]), flush=True)
            # Weights must stay untouched: no optimizer step, no policy change.
            untouched = all(torch.equal(original[k], v) for k, v in model.policy.state_dict().items())
            if not untouched:
                raise RuntimeError("Frozen policy weights changed during probe")
            log_after = plugin_log_text()
            after_marks = count_plugin_marks(log_after, RED_SPAWN_MARK)
            red_fired = all(r["summary"]["red_analysis"]["shotgun_volleys"] > 0
                            for r in results.values())
            integrity = all(r["summary"]["replay_verified"] and r["summary"]["wire_verified"]
                            for r in results.values())
            report = dict(
                stage=1, episodes=results, weights_unchanged=True,
                rejected_total=sum(len(r["summary"]["rejected"]) for r in results.values()),
                plugin_red_spawn_log_delta=after_marks - before_marks,
                plugin_config_mark_present=RED_CFG_MARK in log_after,
                red_enemy_fired=red_fired,
                replay_and_wire_verified=integrity,
                passed=bool(integrity and red_fired and after_marks > before_marks),
            )
            write_json(root / "report.json", report)
            print("passed", report["passed"], "red_fired", red_fired,
                  "spawn_log_delta", report["plugin_red_spawn_log_delta"], flush=True)
            return root, report
        except Exception:
            write_json(root / "interruption.json", dict(error=traceback.format_exc()))
            raise


def verify(root: Path):
    """Offline re-verification of a live stage 1 directory (no game/TCP)."""
    torch.set_num_threads(1)
    setup = p.load(root / "setup.json")
    saved_report = p.load(root / "report.json")
    model, weight_sha, _, original = frozen_model()
    assert weight_sha == setup["weight_sha256"]
    recomputed = {}
    for name, seed, det in EPISODES:
        saved = p.load(root / (name + ".json"))
        folder = root / name / str(saved.get("attempt", 0))
        stats, _ = joint.replay(folder, name, model, seed, det, False, False, red_shotgun=True)
        rows = p.read_rows(folder / (name + ".jsonl"))
        analysis = analyze_rows(rows)
        summary = validate_episode(name, seed, det, rows, stats, analysis)
        for key in ("episode", "seed", "deterministic", "steps", "reason", "seconds", "damage",
                    "starts", "effective", "roll_hits", "contacts", "max_dt_ms", "reset",
                    "red_analysis"):
            assert summary[key] == saved[key], (name, key, summary[key], saved[key])
        recomputed[name] = summary
    assert all(torch.equal(original[k], v) for k, v in model.policy.state_dict().items())
    assert saved_report["passed"] is True
    assert saved_report["red_enemy_fired"] is True
    assert saved_report["replay_and_wire_verified"] is True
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
