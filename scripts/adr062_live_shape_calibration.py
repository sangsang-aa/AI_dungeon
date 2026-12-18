"""ADR-062 stage A-prime: recalibrate threat scoring with live raw-obs shape.

Read-only. Converts ADR-060 Stage 1 replay rows into the container shape used
by ``EtgGymEnv.last_raw_obs`` (``projectiles={"items":[...]}``, enemies under
``room``) and checks that ADR-061 threat scoring now changes directions and
lowers bullet risk. No TCP, no game control, no training.
"""

from __future__ import annotations

import argparse
import glob
import json
import statistics
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
import sys  # noqa: E402

sys.path.insert(0, str(ROOT / "python"))

from etg_gym.wrappers import (  # noqa: E402
    DIR8_VECTORS,
    THREAT_LOOKAHEAD,
    _move_hits_wall,
    _point_threat,
    _safe_wall_escape_dir8,
    _threat_escape_dir8,
)

REPLAY_GLOB = str(
    ROOT
    / "artifacts" / "adr060_wall_escape" / "sessions"
    / "eval_wall_escape_20ep" / "*" / "episode_*.jsonl"
)
DEFAULT_OUT = ROOT / "artifacts" / "adr062_threat_fix" / "adr062_stage_a_prime.json"


def load_rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in sorted(glob.glob(REPLAY_GLOB)):
        episode: list[dict[str, Any]] = []
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                if not line.strip():
                    continue
                row = json.loads(line)
                if row.get("type") == "step":
                    episode.append(row)
        if episode and (episode[-1].get("info") or {}).get("episode_reason") == "death":
            episode = episode[:-1]
        rows.extend(episode)
    return rows


def to_live_shape(row: dict[str, Any]) -> dict[str, Any]:
    live = dict(row)
    live["projectiles"] = {"items": list(row.get("projectiles") or [])}
    # Telemetry flattens enemies to the top level; live raw obs keeps them in
    # room.enemies. Move (do not drop) them so ADR-062 reads the live path.
    live["room"] = {**(row.get("room") or {}), "enemies": list(row.get("enemies") or [])}
    live["enemies"] = []
    return live


def risk_at(raw: dict[str, Any], direction: int, px: float, py: float) -> dict[str, float]:
    vx, vy = DIR8_VECTORS[direction]
    return _point_threat(raw, px + vx * THREAT_LOOKAHEAD, py + vy * THREAT_LOOKAHEAD)


def calibrate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    applied = [row for row in rows if (row.get("info") or {}).get("wall_escape_applied")]
    geo_risk: list[float] = []
    threat_risk: list[float] = []
    changed = 0
    strictly_better = 0
    unsafe = 0
    equal_to_flat = 0
    live_seen_bullets = 0
    mismatches: list[dict[str, Any]] = []

    for row in applied:
        live = to_live_shape(row)
        try:
            original = int((row.get("info") or {}).get("wall_escape_original_move", 0))
        except (TypeError, ValueError):
            continue
        geo = _safe_wall_escape_dir8(live, original)
        threat, _ = _threat_escape_dir8(live, original)
        px = float(row["player"]["x"])
        py = float(row["player"]["y"])

        g_live = risk_at(live, geo, px, py)
        t_live = risk_at(live, threat, px, py)
        g_flat = risk_at(row, geo, px, py)
        t_flat = risk_at(row, threat, px, py)
        keys = ("bullet_risk", "enemy_risk", "nearest_bullet", "bullets_near")
        if all(abs(g_live[k] - g_flat[k]) < 1e-9 for k in keys) and all(
            abs(t_live[k] - t_flat[k]) < 1e-9 for k in keys
        ):
            equal_to_flat += 1
        elif len(mismatches) < 5:
            mismatches.append({"episode": row.get("episode"), "seq": row.get("seq"),
                               "flat": t_flat, "live": t_live})
        live_seen_bullets += int(t_live["bullets_near"] > 0)

        geo_risk.append(g_live["bullet_risk"])
        threat_risk.append(t_live["bullet_risk"])
        changed += int(geo != threat)
        strictly_better += int(t_live["bullet_risk"] < g_live["bullet_risk"] - 1e-6)
        unsafe += int(_move_hits_wall(live, threat))

    n = max(1, len(applied))
    mean_g = statistics.mean(geo_risk) if geo_risk else 0.0
    mean_t = statistics.mean(threat_risk) if threat_risk else 0.0
    return {
        "applied_steps": len(applied),
        "direction_changed_fraction": round(changed / n, 4),
        "strictly_lower_bullet_risk_fraction": round(strictly_better / n, 4),
        "geometry_bullet_risk_mean": round(mean_g, 4),
        "threat_bullet_risk_mean": round(mean_t, 4),
        "risk_reduction_ratio": round(1.0 - mean_t / max(1e-6, mean_g), 4),
        "selected_direction_into_wall": unsafe,
        "live_shape_equals_flat_fraction": round(equal_to_flat / n, 4),
        "live_shape_steps_seeing_bullets": live_seen_bullets,
        "mismatch_examples": mismatches,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    calibration = calibrate(load_rows())
    checks = {
        "applied_rows_available": calibration["applied_steps"] >= 900,
        "direction_changed_ge_10pct": calibration["direction_changed_fraction"] >= 0.10,
        "risk_reduction_ge_15pct": calibration["risk_reduction_ratio"] >= 0.15,
        "no_unsafe_selected_direction": calibration["selected_direction_into_wall"] == 0,
        "live_shape_equals_flat": calibration["live_shape_equals_flat_fraction"] == 1.0,
        "live_shape_sees_bullets": calibration["live_shape_steps_seeing_bullets"] > 0,
    }
    result = {
        "stage": "ADR-062 stage A-prime live-shape calibration",
        "method": "read-only replay analysis; live-shaped raw obs; no TCP/game/training",
        "calibration": calibration,
        "checks": checks,
        "pass": all(checks.values()),
        "adr061_stage_a_baseline": {
            "applied_steps": 965,
            "direction_changed_fraction": 0.1782,
            "geometry_bullet_risk_mean": 0.1437,
            "threat_bullet_risk_mean": 0.1060,
            "risk_reduction_ratio": 0.2629,
            "selected_direction_into_wall": 0,
        },
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8")
    print(json.dumps({"pass": result["pass"], "calibration": calibration},
                     ensure_ascii=False))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
