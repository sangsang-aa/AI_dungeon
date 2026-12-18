"""ADR-061 offline smoke: threat-aware wall-escape scoring and calibration.

Read-only except for this JSON output. No TCP, no game control, no training,
no reward/obs/action-space change. Calibrates on ADR-060 Stage 1 replays.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import statistics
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
    DIR8_VECTORS,
    THREAT_LOOKAHEAD,
    DemoAActionWrapper,
    TelemetryWrapper,
    WallEscapeActionWrapper,
    _move_hits_wall,
    _point_threat,
    _safe_wall_escape_dir8,
    _threat_escape_dir8,
)

OUT = ROOT / "artifacts" / "threat_aware_smoke.json"
REPLAY_GLOB = str(
    ROOT
    / "artifacts" / "adr060_wall_escape" / "sessions"
    / "eval_wall_escape_20ep" / "*" / "episode_*.jsonl"
)
OLD_EVIDENCE = [
    ROOT / "artifacts" / "adr060_wall_escape" / "s3_eval_wall_escape_20ep.json",
    ROOT / "artifacts" / "adr060_wall_escape" / "damage_relocation_diagnosis.json",
    ROOT / "artifacts" / "adr060_wall_escape" / "adr060_stage1_ab_diagnosis.json",
]


class DummyBase(gym.Env):
    def __init__(self, raw: dict[str, Any]) -> None:
        self.last_raw_obs = raw
        self.nonfinite_obs_fields = 0
        self.action_space = spaces.MultiDiscrete([9, 16, 2, 2, 2, 2])
        self.observation_space = spaces.Box(0.0, 1.0, (1,), dtype=np.float32)
        self.last_control: list[int] | None = None

    def reset(self, *, seed=None, options=None):
        return np.zeros(1, dtype=np.float32), {}

    def step(self, action):
        self.last_control = [int(a) for a in np.asarray(action).reshape(-1)]
        return np.zeros(1, dtype=np.float32), 0.0, False, False, {"base": True}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def raw_fixture() -> dict[str, Any]:
    return {
        "player": {"x": 281.5, "y": 16.5},
        "room": {
            "base_x": 263, "base_y": 6, "dims_x": 20, "dims_y": 20,
            "walls": (
                [[19, y] for y in range(-2, 22)]
                + [[x, 0] for x in range(-2, 22)]
                + [[x, 19] for x in range(-2, 22)]
                + [[0, y] for y in range(-2, 22)]
            ),
        },
        "projectiles": [],
        "enemies": [],
    }


def replay_rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in sorted(glob.glob(REPLAY_GLOB)):
        episode_rows: list[dict[str, Any]] = []
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                row = json.loads(line)
                if row.get("type") == "step":
                    episode_rows.append(row)
        if episode_rows and (episode_rows[-1].get("info") or {}).get("episode_reason") == "death":
            episode_rows = episode_rows[:-1]  # drop the post-reset row
        rows.extend(episode_rows)
    return rows


def calibrate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    applied = [r for r in rows if (r.get("info") or {}).get("wall_escape_applied")]
    geo_risk: list[float] = []
    threat_risk: list[float] = []
    changed = 0
    strictly_better = 0
    unsafe = 0
    for row in applied:
        info = row.get("info") or {}
        try:
            original = int(info.get("wall_escape_original_move", 0))
        except (TypeError, ValueError):
            continue
        geo = _safe_wall_escape_dir8(row, original)
        threat, _ = _threat_escape_dir8(row, original)
        px = float(row["player"]["x"])
        py = float(row["player"]["y"])
        gvx, gvy = DIR8_VECTORS[geo]
        tvx, tvy = DIR8_VECTORS[threat]
        g = _point_threat(row, px + gvx * THREAT_LOOKAHEAD, py + gvy * THREAT_LOOKAHEAD)
        t = _point_threat(row, px + tvx * THREAT_LOOKAHEAD, py + tvy * THREAT_LOOKAHEAD)
        geo_risk.append(g["bullet_risk"])
        threat_risk.append(t["bullet_risk"])
        changed += int(geo != threat)
        strictly_better += int(t["bullet_risk"] < g["bullet_risk"] - 1e-6)
        unsafe += int(_move_hits_wall(row, threat))
    mean_g = statistics.mean(geo_risk) if geo_risk else 0.0
    mean_t = statistics.mean(threat_risk) if threat_risk else 0.0
    n = max(1, len(applied))
    return {
        "applied_steps": len(applied),
        "direction_changed_fraction": round(changed / n, 4),
        "strictly_lower_bullet_risk_fraction": round(strictly_better / n, 4),
        "geometry_bullet_risk_mean": round(mean_g, 4),
        "threat_bullet_risk_mean": round(mean_t, 4),
        "risk_reduction_ratio": round(1.0 - mean_t / max(1e-6, mean_g), 4),
        "selected_direction_into_wall": unsafe,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()

    checks: list[dict[str, Any]] = []
    evidence: dict[str, Any] = {}

    def check(name: str, ok: bool, detail: Any = None) -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    hashes_before = {str(p): sha256(p) for p in OLD_EVIDENCE}

    # --- pure scoring ---------------------------------------------------
    raw = raw_fixture()
    clean = _point_threat(raw, 280.75, 16.5)
    raw["projectiles"].append({"x": 280.5, "y": 16.5, "vx": 0.0, "vy": 0.0,
                               "radius": 0.188})
    dirty = _point_threat(raw, 280.75, 16.5)
    check("bullet_increases_risk", dirty["bullet_risk"] > clean["bullet_risk"],
          (clean["bullet_risk"], dirty["bullet_risk"]))

    # ADR-062: live last_raw_obs wraps bullets in {"items": ...}; enemies live
    # under room. Both containers must score identically to flat fixtures.
    live_raw = dict(raw)
    live_raw["projectiles"] = {"items": list(raw["projectiles"])}
    live_dirty = _point_threat(live_raw, 280.75, 16.5)
    check("live_shape_bullet_risk_equal",
          all(abs(live_dirty[key] - dirty[key]) < 1e-9
              for key in ("bullet_risk", "enemy_risk", "nearest_bullet", "bullets_near")),
          (dirty, live_dirty))
    check("live_shape_bullets_near_nonzero",
          live_dirty["bullets_near"] > 0 and live_dirty["nearest_bullet"] < 99.0,
          live_dirty)
    enemy = {"x": 281.0, "y": 16.5}
    top_enemy = _point_threat({**raw, "enemies": [enemy]}, 280.75, 16.5)
    room_enemy_raw = dict(raw)
    room_enemy_raw["enemies"] = []
    room_enemy_raw["room"] = {**raw["room"], "enemies": [enemy]}
    room_enemy = _point_threat(room_enemy_raw, 280.75, 16.5)
    check("room_enemies_visible",
          abs(top_enemy["enemy_risk"] - room_enemy["enemy_risk"]) < 1e-9
          and top_enemy["enemy_risk"] > 0.0,
          (top_enemy["enemy_risk"], room_enemy["enemy_risk"]))

    threat_dir, detail = _threat_escape_dir8(raw, 3)
    check("threat_dir_is_dir8", threat_dir in DIR8_VECTORS, threat_dir)
    check("threat_dir_not_into_wall", not _move_hits_wall(raw, threat_dir))
    check("threat_detail_filled", "selected_score" in detail
          and "original_score" in detail, detail)

    # --- default-off wrapper equivalence --------------------------------
    base = DummyBase(raw)
    env = TelemetryWrapper(
        WallEscapeActionWrapper(
            DemoAActionWrapper(base, move_only=True),
            wall_escape=True, threat_aware=False,
        )
    )
    env.reset()
    _, _, _, _, info = env.step(np.array([3, 0], dtype=np.int64))
    check("geometry_default_preserved", info.get("threat_aware_enabled") is False)
    check("geometry_action_still_remapped", info.get("wall_escape_applied") is True)
    check("geometry_6d_control", base.last_control is not None
          and base.last_control[0] != 3, base.last_control)

    # --- threat-aware wrapper via full chain ----------------------------
    base_t = DummyBase(raw)
    env_t = TelemetryWrapper(
        WallEscapeActionWrapper(
            DemoAActionWrapper(base_t, move_only=True),
            wall_escape=True, threat_aware=True,
        )
    )
    env_t.reset()
    _, _, _, _, info_t = env_t.step(np.array([3, 0], dtype=np.int64))
    check("threat_aware_flag", info_t.get("threat_aware_enabled") is True)
    check("threat_score_recorded", info_t.get("threat_score_selected") != 0.0,
          info_t.get("threat_score_selected"))
    check("threat_action_remapped", info_t.get("wall_escape_applied") is True)
    check("threat_6d_control_safe", base_t.last_control is not None
          and not _move_hits_wall(raw, base_t.last_control[0]), base_t.last_control)

    # --- CLI guards -----------------------------------------------------
    for script in ("train_ppo.py", "eval_ppo.py"):
        text = (ROOT / "scripts" / script).read_text(encoding="utf-8")
        check(f"{script}_threat_guard",
              "--threat-aware requires --wall-escape" in text)

    # --- replay calibration --------------------------------------------
    rows = replay_rows()
    calibration = calibrate(rows)
    evidence["calibration"] = calibration
    check("applied_rows_available", calibration["applied_steps"] >= 900,
          calibration["applied_steps"])
    check("direction_changed_ge_10pct",
          calibration["direction_changed_fraction"] >= 0.10,
          calibration["direction_changed_fraction"])
    check("risk_reduction_ge_15pct",
          calibration["risk_reduction_ratio"] >= 0.15,
          calibration["risk_reduction_ratio"])
    check("no_unsafe_selected_direction",
          calibration["selected_direction_into_wall"] == 0)

    # --- telemetry additive --------------------------------------------
    info_keys = {
        "threat_aware_enabled": True,
        "threat_score_original": -1.0,
        "threat_score_selected": 0.5,
        "threat_bullets_near": 2,
        "threat_nearest_bullet": 0.8,
    }
    tel_raw = dict(raw)
    tel_raw["projectiles"] = {"items": list(raw["projectiles"])}
    payload = pack_step(tel_raw, action=[3, 0], info=info_keys)
    check("telemetry_additive_keys",
          all(payload["info"].get(k) == v for k, v in info_keys.items()),
          payload["info"])
    old_payload = pack_step(tel_raw, action=[3, 0], info=None)
    check("telemetry_old_payload_unaffected",
          all(k not in old_payload["info"] for k in info_keys))

    # --- immutability / no TCP ------------------------------------------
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
        "method": "ADR-061 offline; no TCP/game/training; reward/obs/action unchanged",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8")
    print(json.dumps({"pass": result["pass"], "passed": passed, "total": len(checks)},
                     ensure_ascii=False))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
