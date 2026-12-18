"""ADR-061 stage B: read-only threat-telemetry diagnosis on formal replays.

Consumes the threat-aware 20-episode eval JSON/JSONL and reports whether the
threat scoring actually influenced wall-escape decisions, how often it lowered
risk, and whether damage still followed remap steps. No TCP, no game control,
no reward/obs/action change, no training.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.wrappers import THREAT_LOOKAHEAD, _point_threat  # noqa: E402


def load_rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except (ValueError, TypeError):
                continue
            if row.get("type") == "step":
                rows.append(row)
    rows.sort(key=lambda row: int(row.get("seq", 0)))
    if rows and (rows[-1].get("info") or {}).get("episode_reason") == "death":
        rows = rows[:-1]  # drop post-reset row
    return rows


def as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def raw_shape_probe(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compare flattened replay rows with the live raw-obs container shape."""
    flat_seen = 0
    lost = 0
    examples: list[dict[str, Any]] = []
    for row in rows:
        bullets = row.get("projectiles") or []
        if not bullets:
            continue
        player = row.get("player") or {}
        px = as_float(player.get("x"))
        py = as_float(player.get("y"))
        target = (px + THREAT_LOOKAHEAD, py)
        flat = _point_threat(row, *target)
        if flat["bullets_near"] <= 0:
            continue
        flat_seen += 1
        live = dict(row)
        live["projectiles"] = {"items": bullets}
        live["enemies"] = []  # live raw obs keeps enemies under room, not top level
        wrapped = _point_threat(live, *target)
        if wrapped["bullets_near"] == 0:
            lost += 1
            if len(examples) < 3:
                examples.append({
                    "episode": row.get("episode"),
                    "seq": row.get("seq"),
                    "bullets": len(bullets),
                    "flat": flat,
                    "live_shape": wrapped,
                })
    return {
        "rows_with_flat_bullet_risk": flat_seen,
        "rows_lost_with_live_raw_shape": lost,
        "examples": examples,
    }


def analyze_episode(rows: list[dict[str, Any]]) -> dict[str, Any]:
    enabled = 0
    applied = 0
    direction_changed = 0
    score_higher = 0
    score_equal = 0
    score_lower = 0
    orig_risks: list[float] = []
    sel_risks: list[float] = []
    bullets_near: list[int] = []
    nearest_bullets: list[float] = []
    remap_hits_1 = 0
    remap_hits_3 = 0

    for i, row in enumerate(rows):
        info = row.get("info") or {}
        enabled += int(bool(info.get("threat_aware_enabled", False)))
        is_applied = bool(info.get("wall_escape_applied", False))
        orig = as_float(info.get("threat_score_original"), 0.0)
        sel = as_float(info.get("threat_score_selected"), 0.0)
        bullets = as_int(info.get("threat_bullets_near"), 0)
        nearest = as_float(info.get("threat_nearest_bullet"), -1.0)
        bullets_near.append(bullets)
        if nearest >= 0:
            nearest_bullets.append(nearest)

        if is_applied:
            applied += 1
            orig_risks.append(orig)
            sel_risks.append(sel)
            original_move = as_int(info.get("wall_escape_original_move"), -1)
            effective_move = as_int(info.get("wall_escape_effective_move"), -1)
            direction_changed += int(original_move != effective_move)
            # Higher threat_score is safer: more inward and less bullet/enemy risk.
            if sel > orig + 1e-9:
                score_higher += 1
            elif sel < orig - 1e-9:
                score_lower += 1
            else:
                score_equal += 1

            hp_now = as_float((row.get("player") or {}).get("hp"), 0.0)
            for offset in range(1, min(3, len(rows) - i - 1) + 1):
                hp_next = as_float((rows[i + offset].get("player") or {}).get("hp"), 0.0)
                if hp_now - hp_next >= 0.25:
                    if offset == 1:
                        remap_hits_1 += 1
                    remap_hits_3 += 1
                    break

    return {
        "steps": len(rows),
        "threat_aware_enabled_steps": enabled,
        "wall_escape_applied_steps": applied,
        "direction_changed_on_applied_steps": direction_changed,
        "applied_score_higher_steps": score_higher,
        "applied_score_equal_steps": score_equal,
        "applied_score_lower_steps": score_lower,
        "applied_mean_threat_score_original": round(statistics.mean(orig_risks), 4) if orig_risks else 0.0,
        "applied_mean_threat_score_selected": round(statistics.mean(sel_risks), 4) if sel_risks else 0.0,
        "mean_threat_bullets_near": round(statistics.mean(bullets_near), 4) if bullets_near else 0.0,
        "steps_with_bullets_near": sum(1 for value in bullets_near if value > 0),
        "steps_with_nearest_bullet": len(nearest_bullets),
        "mean_nearest_bullet": round(statistics.mean(nearest_bullets), 4) if nearest_bullets else 0.0,
        "remap_followed_by_hit_within_1": remap_hits_1,
        "remap_followed_by_hit_within_3": remap_hits_3,
    }


def aggregate(episodes: list[dict[str, Any]]) -> dict[str, Any]:
    float_keys = {
        "applied_mean_threat_score_original",
        "applied_mean_threat_score_selected",
        "mean_threat_bullets_near",
        "mean_nearest_bullet",
    }
    skip_keys = float_keys | {"index", "deterministic"}
    total = {key: 0 for key in episodes[0] if key not in skip_keys} if episodes else {}
    for episode in episodes:
        for key, value in episode.items():
            if key not in skip_keys:
                total[key] += int(value)
    if episodes:
        for key in ("applied_mean_threat_score_original", "applied_mean_threat_score_selected"):
            total[key] = round(
                statistics.mean(float(e[key]) for e in episodes if e["wall_escape_applied_steps"] > 0),
                4,
            )
        for key in ("mean_threat_bullets_near", "mean_nearest_bullet"):
            total[key] = round(statistics.mean(float(e[key]) for e in episodes), 4)
    return total


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--eval-json", type=Path, required=True)
    parser.add_argument("--replays", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    payload = json.loads(args.eval_json.read_text(encoding="utf-8"))
    files = [p for p in sorted(args.replays.rglob("episode_*.jsonl")) if p.stat().st_size > 0]
    if len(files) != len(payload["episodes"]):
        raise SystemExit(f"replay count {len(files)} != eval episodes {len(payload['episodes'])}")

    episodes = []
    all_rows: list[dict[str, Any]] = []
    for spec, path in zip(payload["episodes"], files):
        rows = load_rows(path)
        all_rows.extend(rows)
        metrics = analyze_episode(rows)
        metrics["index"] = spec["index"]
        metrics["deterministic"] = bool(spec["deterministic"])
        episodes.append(metrics)

    result = {
        "stage": "ADR-061 stage B threat-telemetry diagnosis",
        "method": "read-only replay analysis; no TCP/game/reward/obs/action change",
        "score_semantics": "higher threat_score = safer (more inward, less bullet/enemy risk)",
        "eval_json": str(args.eval_json),
        "replay_root": str(args.replays),
        "raw_shape_probe": raw_shape_probe(all_rows),
        "aggregate": aggregate(episodes),
        "episodes": episodes,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    agg = result["aggregate"]
    print(
        f"applied={agg['wall_escape_applied_steps']} "
        f"changed_dir={agg['direction_changed_on_applied_steps']} "
        f"score_higher={agg['applied_score_higher_steps']} "
        f"score_lower={agg['applied_score_lower_steps']}"
    )
    print(
        f"mean risk original={agg['applied_mean_threat_score_original']} "
        f"selected={agg['applied_mean_threat_score_selected']}"
    )
    print(f"remap hits within 3={agg['remap_followed_by_hit_within_3']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
