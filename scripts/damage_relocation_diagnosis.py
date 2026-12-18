"""ADR-060 post-stage-1 read-only diagnosis: where the damage moved.

Compares ADR-059 baseline with ADR-060 Stage 1 wall-escape A/B replays.
No TCP, no game control, no reward/obs/action change, no training.

Sources are distance heuristics (projectile<=0.55m, enemy<=0.85m); the final
hit state can be unavailable because the projectile is removed on reset, so
source labels are diagnostic, not an engine truth.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
import sys  # noqa: E402

sys.path.insert(0, str(ROOT / "python"))

from etg_gym.wrappers import NEAR_WALL_DIST, wall_distance  # noqa: E402


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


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
        rows = rows[:-1]
    return rows


def player_xy(row: dict[str, Any]) -> tuple[float, float]:
    player = row.get("player") or {}
    return float(player.get("x", 0.0)), float(player.get("y", 0.0))


def local_xy(row: dict[str, Any]) -> tuple[float, float]:
    room = row.get("room") or {}
    px, py = player_xy(row)
    return px - float(room.get("base_x", 0)), py - float(room.get("base_y", 0))


def is_pinned(row: dict[str, Any]) -> bool:
    return local_xy(row)[0] > 18.0


def is_near(row: dict[str, Any]) -> bool:
    info = row.get("info") or {}
    if "near_wall" in info:
        return bool(info["near_wall"])
    dist = wall_distance(row)
    return dist is not None and dist <= NEAR_WALL_DIST


def effective_move(row: dict[str, Any]) -> int:
    info = row.get("info") or {}
    value = info.get("wall_escape_effective_move")
    if value is None:
        action = row.get("action") or [0]
        try:
            return int(action[0])
        except (TypeError, ValueError, IndexError):
            return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def original_move(row: dict[str, Any]) -> int:
    action = row.get("action") or [0]
    try:
        return int(action[0])
    except (TypeError, ValueError, IndexError):
        return 0


def nearest_enemy(row: dict[str, Any]) -> float | None:
    px, py = player_xy(row)
    best: float | None = None
    for enemy in row.get("enemies") or []:
        try:
            d = math.hypot(px - float(enemy["x"]), py - float(enemy["y"]))
        except (KeyError, TypeError, ValueError):
            continue
        if best is None or d < best:
            best = d
    return best


def nearest_projectile(row: dict[str, Any]) -> tuple[float | None, int, int]:
    px, py = player_xy(row)
    best: float | None = None
    count06 = count10 = 0
    for bullet in row.get("projectiles") or []:
        try:
            d = math.hypot(px - float(bullet["x"]), py - float(bullet["y"]))
        except (KeyError, TypeError, ValueError):
            continue
        best = d if best is None or d < best else best
        count06 += int(d <= 0.6)
        count10 += int(d <= 1.0)
    return best, count06, count10


def source_guess(enemy_d: float | None, proj_d: float | None) -> str:
    # Player radius ~0.5m + bullet radius 0.188m; the damaging projectile can
    # be gone by the HP-drop row, so a 0.9m current-or-previous threshold is
    # more appropriate here than the 0.55m used for static death rows.
    if proj_d is not None and proj_d <= 0.9:
        return "projectile_contact"
    if enemy_d is not None and enemy_d <= 0.85:
        return "enemy_contact"
    return "unknown"


def steps_since_remap(rows: list[dict[str, Any]], index: int) -> int | None:
    for offset in range(1, index + 1):
        info = rows[index - offset].get("info") or {}
        if info.get("wall_escape_applied"):
            return offset
    return None


def action_changed_within(rows: list[dict[str, Any]], index: int, window: int = 3) -> bool:
    current = effective_move(rows[index])
    for i in range(max(0, index - window), index):
        if effective_move(rows[i]) not in (0, current):
            return True
    return False


def hit_record(rows: list[dict[str, Any]], index: int, spec: dict[str, Any]) -> dict[str, Any]:
    row = rows[index]
    prev = rows[index - 1]
    info = row.get("info") or {}
    px, py = player_xy(row)
    ppx, ppy = player_xy(prev)
    lx, ly = local_xy(row)
    proj_d, proj06, proj10 = nearest_projectile(row)
    enemy_d = nearest_enemy(row)
    proj_prev_d, _, _ = nearest_projectile(prev)
    enemy_prev_d = nearest_enemy(prev)
    hp_before = float((prev.get("player") or {}).get("hp", 0.0))
    hp_after = float((row.get("player") or {}).get("hp", 0.0))
    src = source_guess(enemy_d, proj_d)
    if src == "unknown":
        src = source_guess(
            enemy_d if enemy_d is not None else enemy_prev_d,
            proj_d if proj_d is not None else proj_prev_d,
        )
    return {
        "episode": spec["index"],
        "deterministic": bool(spec["deterministic"]),
        "step": index,
        "survival_s": spec["survival_s"],
        "local_x": round(lx, 3),
        "local_y": round(ly, 3),
        "pinned": is_pinned(row),
        "near_wall": is_near(row),
        "damage": round(hp_before - hp_after, 4),
        "source_guess": src,
        "nearest_projectile": None if proj_d is None else round(proj_d, 3),
        "nearest_projectile_prev": None if proj_prev_d is None else round(proj_prev_d, 3),
        "projectiles_within_0_6": proj06,
        "projectiles_within_1_0": proj10,
        "nearest_enemy": None if enemy_d is None else round(enemy_d, 3),
        "nearest_enemy_prev": None if enemy_prev_d is None else round(enemy_prev_d, 3),
        "original_move": original_move(row),
        "effective_move": effective_move(row),
        "displacement": round(math.hypot(px - ppx, py - ppy), 4),
        "wall_escape_applied": bool(info.get("wall_escape_applied", False)),
        "steps_since_last_remap": steps_since_remap(rows, index),
        "action_changed_within_3": action_changed_within(rows, index),
        "reward_effective_dt": info.get("reward_effective_dt"),
    }


def summarize_zone(hits: list[dict[str, Any]]) -> dict[str, Any]:
    if not hits:
        return {"count": 0}
    sources = Counter(h["source_guess"] for h in hits)
    proj = [h["nearest_projectile"] for h in hits if h["nearest_projectile"] is not None]
    enemy = [h["nearest_enemy"] for h in hits if h["nearest_enemy"] is not None]
    disp = [h["displacement"] for h in hits]
    return {
        "count": len(hits),
        "source_guess": dict(sources),
        "nearest_projectile_mean": round(statistics.mean(proj), 3) if proj else None,
        "nearest_enemy_mean": round(statistics.mean(enemy), 3) if enemy else None,
        "displacement_mean": round(statistics.mean(disp), 4),
        "action_changed_within_3_fraction": round(
            sum(1 for h in hits if h["action_changed_within_3"]) / len(hits), 4
        ),
        "local_x_mean": round(statistics.mean(h["local_x"] for h in hits), 3),
        "local_y_mean": round(statistics.mean(h["local_y"] for h in hits), 3),
    }


def remap_risk(rows_by_episode: list[list[dict[str, Any]]]) -> dict[str, Any]:
    applied = 0
    followed = Counter()
    details: list[dict[str, Any]] = []
    for rows in rows_by_episode:
        for i, row in enumerate(rows[:-1]):
            info = row.get("info") or {}
            if not info.get("wall_escape_applied"):
                continue
            applied += 1
            hit_within = None
            for gap in range(1, 4):
                j = i + gap
                if j >= len(rows):
                    break
                hp_before = float((rows[j - 1].get("player") or {}).get("hp", 0.0))
                hp_after = float((rows[j].get("player") or {}).get("hp", 0.0))
                if hp_before - hp_after >= 0.25:
                    hit_within = gap
                    break
            followed[hit_within] += 1
            if hit_within is not None and len(details) < 40:
                details.append({
                    "step": i,
                    "hit_after_steps": hit_within,
                    "original_move": original_move(row),
                    "effective_move": effective_move(row),
                    "local_xy": [round(v, 3) for v in local_xy(row)],
                })
    return {
        "applied_steps": applied,
        "hit_within_1_2_3_steps": sum(v for k, v in followed.items() if k is not None),
        "hit_within_1_2_3_ratio": round(
            sum(v for k, v in followed.items() if k is not None) / max(1, applied), 4
        ),
        "hit_gap_distribution": {str(k): v for k, v in sorted(
            ((k, v) for k, v in followed.items()), key=lambda kv: str(kv[0])
        )},
        "samples": details,
    }


def summarize_run(label: str, eval_json: Path, replay_root: Path) -> dict[str, Any]:
    payload = load_json(eval_json)
    files = [p for p in sorted(replay_root.rglob("episode_*.jsonl")) if p.stat().st_size > 0]
    if len(files) != len(payload["episodes"]):
        raise SystemExit(f"{label}: replay count {len(files)} != eval episodes {len(payload['episodes'])}")
    rows_by_episode: list[list[dict[str, Any]]] = []
    hits: list[dict[str, Any]] = []
    for spec, path in zip(payload["episodes"], files):
        rows = load_rows(path)
        rows_by_episode.append(rows)
        for i in range(1, len(rows)):
            hp_before = float((rows[i - 1].get("player") or {}).get("hp", 0.0))
            hp_after = float((rows[i].get("player") or {}).get("hp", 0.0))
            if hp_before - hp_after >= 0.25:
                hits.append(hit_record(rows, i, spec))

    free = [h for h in hits if not h["pinned"]]
    pinned = [h for h in hits if h["pinned"]]
    det_free = [h for h in free if h["deterministic"]]
    smp_free = [h for h in free if not h["deterministic"]]
    bins = Counter(
        f"x{int(min(4, max(0, h['local_x'] // 4)))}-y{int(min(4, max(0, h['local_y'] // 4)))}"
        for h in free
    )
    free_remap_gaps = [h["steps_since_last_remap"] for h in free
                       if h["steps_since_last_remap"] is not None]
    return {
        "label": label,
        "eval_json": str(eval_json),
        "replay_root": str(replay_root),
        "hit_total": len(hits),
        "pinned_hits": summarize_zone(pinned),
        "free_hits": summarize_zone(free),
        "det_free_hits": summarize_zone(det_free),
        "smp_free_hits": summarize_zone(smp_free),
        "free_hit_local_bins": dict(bins.most_common(10)),
        "free_hits_with_remap_history": len(free_remap_gaps),
        "free_hits_within_3_after_remap": sum(1 for g in free_remap_gaps if g <= 3),
        "remap_risk": remap_risk(rows_by_episode),
        "hits": hits,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline-json", type=Path, required=True)
    parser.add_argument("--baseline-replays", type=Path, required=True)
    parser.add_argument("--treatment-json", type=Path, required=True)
    parser.add_argument("--treatment-replays", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--baseline-label", default="adr059_baseline")
    parser.add_argument("--treatment-label", default="adr060_wall_escape_on")
    parser.add_argument("--stage", default="ADR-060 post-stage-1 damage relocation diagnosis")
    args = parser.parse_args()

    baseline = summarize_run(args.baseline_label, args.baseline_json, args.baseline_replays)
    treatment = summarize_run(args.treatment_label, args.treatment_json, args.treatment_replays)
    result = {
        "stage": args.stage,
        "method": "read-only replay analysis; no TCP/game/reward/obs/action change",
        "source_heuristic": "projectile<=0.9m on current-or-previous row / enemy<=0.85m; projectile can be removed on the HP-drop row",
        "baseline": baseline,
        "treatment": treatment,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8")
    b, t = baseline, treatment
    print(f"free hits: det {b['det_free_hits']['count']}->{t['det_free_hits']['count']}, "
          f"smp {b['smp_free_hits']['count']}->{t['smp_free_hits']['count']}")
    print(f"treatment free source: {t['free_hits']['source_guess']}")
    print(f"remap followed by hit<=3: {t['remap_risk']['hit_within_1_2_3_ratio']} "
          f"({t['remap_risk']['hit_within_1_2_3_steps']}/{t['remap_risk']['applied_steps']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
