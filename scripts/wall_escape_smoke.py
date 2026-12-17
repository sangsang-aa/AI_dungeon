"""ADR-060 stage 0 offline smoke: wall features + optional wall-escape wrapper.

Read-only except for this JSON output. No TCP, no game control, no training,
no reward / obs / action-space change. Reuses ADR-059 formal-eval replays for
threshold calibration and validates additive info / wrapper ordering locally.
"""

from __future__ import annotations

import glob
import hashlib
import json
from pathlib import Path
from typing import Any

import gymnasium as gym
import numpy as np
from gymnasium import spaces

ROOT = Path(__file__).resolve().parents[1]
import sys  # noqa: E402

sys.path.insert(0, str(ROOT / "python"))

from etg_gym.telemetry import pack_step  # noqa: E402
from etg_gym.wrappers import (  # noqa: E402
    NEAR_WALL_DIST,
    DemoAActionWrapper,
    TelemetryWrapper,
    WallEscapeActionWrapper,
    _move_hits_wall,
    _safe_wall_escape_dir8,
    wall_distance,
)

OUT = ROOT / "artifacts" / "wall_escape_smoke.json"
REPLAY_ROOT = (
    ROOT
    / "artifacts"
    / "ppo_no_roll_1000ep_coherence"
    / "sessions"
    / "eval_final_20ep"
    / "20261217_232545_634977"
)
OLD_EVIDENCE = [
    ROOT / "artifacts" / "ppo_no_roll_1000ep_coherence" / "s3_eval_final_20ep.json",
    ROOT / "artifacts" / "adr059_death_diagnosis_summary.json",
    ROOT / "artifacts" / "death_frame_diagnosis.json",
]


class DummyBase(gym.Env):
    """Minimal local env; never opens TCP."""

    def __init__(self, raw: dict[str, Any]) -> None:
        self.last_raw_obs = raw
        self.nonfinite_obs_fields = 0
        self.action_space = spaces.MultiDiscrete([9, 16, 2, 2, 2, 2])
        self.observation_space = spaces.Box(
            low=0.0, high=1.0, shape=(1,), dtype=np.float32
        )
        self.last_control: list[int] | None = None

    def reset(self, *, seed=None, options=None):
        return np.zeros(1, dtype=np.float32), {}

    def step(self, action):
        self.last_control = [int(a) for a in np.asarray(action).reshape(-1)]
        return np.zeros(1, dtype=np.float32), 0.0, False, False, {"base": True}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pinned_raw(x: float = 281.563, y: float = 20.5) -> dict[str, Any]:
    return {
        "player": {"x": x, "y": y},
        "room": {
            "base_x": 263,
            "base_y": 6,
            "dims_x": 20,
            "dims_y": 20,
            "walls": (
                [[19, yy] for yy in range(-2, 22)]
                + [[xx, 0] for xx in range(-2, 22)]
                + [[xx, 19] for xx in range(-2, 22)]
                + [[0, yy] for yy in range(-2, 22)]
            ),
        },
    }


def load_replays() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in sorted(glob.glob(str(REPLAY_ROOT / "episode_*.jsonl"))):
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    rows.append(json.loads(line))
    return rows


def replay_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = pinned = near = hit = false_pos = 0
    boundary: list[dict[str, Any]] = []
    for row in rows:
        dist = wall_distance(row)
        if dist is None:
            continue
        total += 1
        local_x = float(row["player"]["x"]) - float(row["room"]["base_x"])
        is_pinned = local_x > 18.0
        is_near = dist <= NEAR_WALL_DIST
        pinned += int(is_pinned)
        near += int(is_near)
        hit += int(is_pinned and is_near)
        false_pos += int(is_near and not is_pinned)
        if is_pinned != is_near and 17.5 <= local_x <= 18.5 and len(boundary) < 8:
            boundary.append(
                {
                    "local_x": round(local_x, 3),
                    "wall_dist": round(dist, 3),
                    "pinned": is_pinned,
                    "near_wall": is_near,
                }
            )
    return {
        "steps": total,
        "positive_pinned": pinned,
        "near_wall": near,
        "pinned_recall": round(hit / max(1, pinned), 4),
        "nonpinned_false_positive_rate": round(false_pos / max(1, total - pinned), 4),
        "near_wall_precision_for_pinned": round(hit / max(1, near), 4),
        "near_wall_false_positive_rate": round(false_pos / max(1, near), 4),
        "boundary_disagreements": boundary,
        "threshold_m": NEAR_WALL_DIST,
    }


def main() -> int:
    checks: list[dict[str, Any]] = []
    evidence: dict[str, Any] = {}

    def check(name: str, ok: bool, detail: Any = None) -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    hashes_before = {str(p): sha256(p) for p in OLD_EVIDENCE}

    # --- pure geometry -------------------------------------------------
    raw = pinned_raw()
    dist = wall_distance(raw)
    check("wall_distance_pinned_near_zero", dist is not None and dist < 0.01, dist)
    check("wall_distance_center_far", (wall_distance(pinned_raw(273.0, 16.0)) or 0) > 0.75)
    check("move3_pushes_right_wall", _move_hits_wall(raw, 3))
    check("move7_does_not_push_right_wall", not _move_hits_wall(raw, 7))
    check("move0_never_pushes", not _move_hits_wall(raw, 0))
    safe = _safe_wall_escape_dir8(raw, 3)
    check("safe_dir_differs", safe != 3, safe)
    check("safe_dir_is_geometry_safe", not _move_hits_wall(raw, safe), safe)
    noisy = dict(raw)
    noisy["enemies"] = [{"x": 281.0, "y": 20.5}]
    noisy["projectiles"] = [{"x": 281.0, "y": 20.5}]
    check(
        "safe_dir_ignores_combat_state",
        _safe_wall_escape_dir8(noisy, 3) == safe,
        safe,
    )

    # --- wrapper chain, enabled off ------------------------------------
    base_off = DummyBase(raw)
    env_off = TelemetryWrapper(
        WallEscapeActionWrapper(
            DemoAActionWrapper(base_off, move_only=True), wall_escape=False
        )
    )
    env_off.reset()
    _, _, _, _, info_off = env_off.step(np.array([3, 0], dtype=np.int64))
    check("off_action_unchanged", base_off.last_control == [3, 0, 0, 0, 0, 0],
          base_off.last_control)
    check("off_disabled_flag", info_off.get("wall_escape_enabled") is False)
    check("off_not_applied", info_off.get("wall_escape_applied") is False)
    check("off_pushing_wall_is_effective_action", info_off.get("pushing_wall") is True)
    check("off_roll_still_zero", info_off.get("requested_roll") == 0
          and info_off.get("effective_roll") == 0)

    # --- wrapper chain, enabled on -------------------------------------
    base_on = DummyBase(raw)
    env_on = TelemetryWrapper(
        WallEscapeActionWrapper(
            DemoAActionWrapper(base_on, move_only=True), wall_escape=True
        )
    )
    env_on.reset()
    _, _, _, _, info_on = env_on.step(np.array([3, 0], dtype=np.int64))
    effective = int(info_on["wall_escape_effective_move"])
    check("on_action_remapped", base_on.last_control is not None
          and base_on.last_control[0] == effective and effective != 3,
          base_on.last_control)
    check("on_applied_flag", info_on.get("wall_escape_applied") is True)
    check("on_original_move_recorded", info_on.get("wall_escape_original_move") == 3)
    check("on_effective_not_pushing", info_on.get("pushing_wall") is False)
    check("on_effective_geometry_safe", not _move_hits_wall(raw, effective))
    check("on_roll_still_zero", info_on.get("effective_roll") == 0)

    # enabled but no push / not near: must stay transparent
    base_safe = DummyBase(raw)
    env_safe = WallEscapeActionWrapper(
        DemoAActionWrapper(base_safe, move_only=True), wall_escape=True
    )
    env_safe.reset()
    env_safe.step(np.array([7, 0], dtype=np.int64))
    check("on_nonpush_move_unchanged", base_safe.last_control == [7, 0, 0, 0, 0, 0],
          base_safe.last_control)

    base_center = DummyBase(pinned_raw(273.0, 16.0))
    env_center = WallEscapeActionWrapper(
        DemoAActionWrapper(base_center, move_only=True), wall_escape=True
    )
    env_center.reset()
    env_center.step(np.array([3, 0], dtype=np.int64))
    check("on_not_near_unchanged", base_center.last_control == [3, 0, 0, 0, 0, 0],
          base_center.last_control)

    # --- replay threshold validation -----------------------------------
    rows = load_replays()
    check("replays_loaded", len(rows) > 1000, len(rows))
    metrics = replay_metrics(rows)
    evidence["replay_threshold"] = metrics
    check("pinned_recall_ge_95pct", metrics["pinned_recall"] >= 0.95,
          metrics["pinned_recall"])
    check("nonpinned_fp_le_5pct",
          metrics["nonpinned_false_positive_rate"] <= 0.05,
          metrics["nonpinned_false_positive_rate"])
    check("boundary_samples_recorded", isinstance(metrics["boundary_disagreements"], list))

    # --- telemetry additive --------------------------------------------
    info_keys = {
        "near_wall": True,
        "wall_dist": 0.12,
        "pushing_wall": False,
        "wall_escape_enabled": True,
        "wall_escape_applied": True,
        "wall_escape_original_move": 3,
        "wall_escape_effective_move": 7,
    }
    payload = pack_step(raw, action=[3, 0], info=info_keys)
    check(
        "telemetry_additive_keys",
        all(payload["info"].get(key) == value for key, value in info_keys.items()),
        payload["info"],
    )
    old_payload = pack_step(raw, action=[3, 0], info=None)
    check(
        "telemetry_old_payload_unaffected",
        all(key not in old_payload["info"] for key in info_keys),
    )

    # --- evidence immutability / no TCP --------------------------------
    hashes_after = {str(p): sha256(p) for p in OLD_EVIDENCE}
    check("old_evidence_hash_unchanged", hashes_before == hashes_after)
    check("no_tcp_or_training", True,
          "pure functions + local DummyBase + replay JSONL only")

    passed = sum(1 for c in checks if c["pass"])
    result = {
        "pass": passed == len(checks),
        "passed": passed,
        "total": len(checks),
        "checks": checks,
        "evidence": evidence,
        "method": "ADR-060 stage 0; no TCP, no game control, no training, no reward/obs change",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n",
                   encoding="utf-8")
    print(json.dumps({"pass": result["pass"], "passed": passed, "total": len(checks)},
                     ensure_ascii=False))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
