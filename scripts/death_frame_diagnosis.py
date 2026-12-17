#!/usr/bin/env python3
"""Read-only frame-level diagnosis of eval deaths.

Consumes recorded JSONL replays only. No TCP, no game control, no reward change.
The final replay row of a death episode is the post-reset row (hp restored,
reward includes the death penalty), so the *pre-death* row is the last row
before it. All distances are world units in the fixed arena.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
from pathlib import Path
from typing import Any


def load_rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except (ValueError, TypeError):
                continue
            if row.get("type") == "step":
                rows.append(row)
    rows.sort(key=lambda row: int(row.get("seq", 0)))
    return rows


def distance(ax: float, ay: float, bx: float, by: float) -> float:
    return math.hypot(ax - bx, ay - by)


def player_xy(row: dict[str, Any]) -> tuple[float, float]:
    player = row.get("player") or {}
    return float(player.get("x", 0.0)), float(player.get("y", 0.0))


def nearest_enemy(row: dict[str, Any]) -> tuple[float | None, float | None]:
    px, py = player_xy(row)
    best: tuple[float, float] | None = None
    for enemy in row.get("enemies") or []:
        try:
            d = distance(px, py, float(enemy["x"]), float(enemy["y"]))
            r = float(enemy.get("radius", 0.375))
        except (KeyError, TypeError, ValueError):
            continue
        if best is None or d < best[0]:
            best = (d, r)
    return (best[0], best[1]) if best else (None, None)


def projectile_pressure(row: dict[str, Any]) -> dict[str, float | int | None]:
    px, py = player_xy(row)
    distances: list[tuple[float, float]] = []
    for projectile in row.get("projectiles") or []:
        try:
            d = distance(px, py, float(projectile["x"]), float(projectile["y"]))
            r = float(projectile.get("radius", 0.188))
        except (KeyError, TypeError, ValueError):
            continue
        distances.append((d, r))
    if not distances:
        return {"nearest": None, "nearest_radius": None, "count": 0, "within_0_6": 0, "within_1_0": 0}
    distances.sort(key=lambda item: item[0])
    return {
        "nearest": distances[0][0],
        "nearest_radius": distances[0][1],
        "count": len(distances),
        "within_0_6": sum(1 for d, _ in distances if d <= 0.6),
        "within_1_0": sum(1 for d, _ in distances if d <= 1.0),
    }


def wall_margin(row: dict[str, Any]) -> float | None:
    room = row.get("room") or {}
    try:
        base_x, base_y = float(room["base_x"]), float(room["base_y"])
        dims_x, dims_y = float(room["dims_x"]), float(room["dims_y"])
    except (KeyError, TypeError, ValueError):
        return None
    px, py = player_xy(row)
    lx, ly = px - base_x, py - base_y
    # Fixed arena wall cells: x=0/19, y=0/1/19/20/21; walkable interior is
    # x in [1,18], y in [2,18]. Negative margin means the player centre is in
    # the wall band (observed: knockback can push the centre into the band).
    return round(min(lx - 1.0, dims_x - 2.0 - lx, ly - 2.0, dims_y - 2.0 - ly), 4)


def action_dir(row: dict[str, Any]) -> int:
    action = row.get("action") or [0]
    try:
        return int(action[0])
    except (TypeError, ValueError, IndexError):
        return 0


def info_number(info: dict[str, Any], key: str, default: float = 0.0) -> float:
    try:
        return float(info.get(key, default))
    except (TypeError, ValueError):
        return default


def changed_within(row_index: int, rows: list[dict[str, Any]], window: int = 3) -> bool:
    current = action_dir(rows[row_index]) if row_index < len(rows) else 0
    for i in range(max(0, row_index - window), row_index):
        if action_dir(rows[i]) not in (0, current):
            return True
    return False


def source_guess(enemy_d: float | None, projectile_d: float | None) -> str:
    if projectile_d is not None and projectile_d <= 0.55:
        return "projectile_contact"
    if enemy_d is not None and enemy_d <= 0.85:
        return "enemy_contact"
    return "unknown"


def event_record(
    rows: list[dict[str, Any]],
    index: int,
    kind: str,
    reset_row: int | None = None,
) -> dict[str, Any]:
    row = rows[index]  # state row: for death this is the last pre-reset row
    info = row.get("info") or {}
    enemy_d, enemy_r = nearest_enemy(row)
    projectiles = projectile_pressure(row)
    hp_before = float((rows[index - 1].get("player") or {}).get("hp", 0.0)) if index > 0 else None
    hp_after = float((row.get("player") or {}).get("hp", 0.0))
    if kind == "death" and reset_row is not None:
        hp_after = 0.0
    return {
        "kind": kind,
        "row_index": index,
        "t": round(float(row.get("t", 0.0)), 3),
        "hp_before": hp_before,
        "hp_after": hp_after,
        "damage": round(max(0.0, (hp_before or hp_after) - hp_after), 4) if kind in ("hit", "death") else None,
        "reset_row": reset_row,
        "reset_reward": round(float(rows[reset_row].get("reward", 0.0)), 4) if reset_row is not None else None,
        "action": action_dir(row),
        "displacement": round(info_number(info, "displacement"), 4),
        "move_factor": round(info_number(info, "move_factor", 1.0), 4),
        "window_factor": round(info_number(info, "window_factor", 1.0), 4),
        "coherence_factor": round(info_number(info, "coherence_factor", 1.0), 4),
        "reward_effective_dt": round(info_number(info, "reward_effective_dt"), 5),
        "nearest_enemy": None if enemy_d is None else round(enemy_d, 4),
        "nearest_enemy_radius": enemy_r,
        "nearest_projectile": None if projectiles["nearest"] is None else round(float(projectiles["nearest"]), 4),
        "projectiles": projectiles["count"],
        "projectiles_within_0_6": projectiles["within_0_6"],
        "projectiles_within_1_0": projectiles["within_1_0"],
        "wall_margin": wall_margin(row),
        "direction_change_within_3": changed_within(index, rows),
        "source_guess": source_guess(enemy_d, projectiles["nearest"] if projectiles["nearest"] is not None else None),
        "reward": round(float(row.get("reward", 0.0)), 4),
    }


def last_window(rows: list[dict[str, Any]], size: int = 45) -> dict[str, Any]:
    # Exclude the post-reset death row; use up to `size` decision steps (~3s game time).
    end = len(rows) - 1
    start = max(0, end - size)
    window = rows[start:end]
    if not window:
        return {}
    proj = [projectile_pressure(row) for row in window]
    enemies = [nearest_enemy(row)[0] for row in window]
    walls = [wall_margin(row) for row in window]
    disps = [info_number(row.get("info") or {}, "displacement") for row in window]
    hit_flags = []
    for i in range(start + 1, end):
        try:
            prev_hp = float((rows[i - 1]["player"])["hp"])
            hp = float((rows[i]["player"])["hp"])
        except (KeyError, TypeError, ValueError):
            continue
        if prev_hp - hp >= 0.25:
            hit_flags.append(i)
    return {
        "steps": len(window),
        "steps_with_projectiles": sum(1 for p in proj if p["count"]),
        "mean_nearest_projectile_when_present": round(
            statistics.mean(float(p["nearest"]) for p in proj if p["nearest"] is not None), 4
        ) if any(p["nearest"] is not None for p in proj) else None,
        "min_nearest_projectile": round(
            min(float(p["nearest"]) for p in proj if p["nearest"] is not None), 4
        ) if any(p["nearest"] is not None for p in proj) else None,
        "steps_projectile_within_0_6": sum(int(p["within_0_6"]) for p in proj),
        "mean_nearest_enemy": round(statistics.mean(d for d in enemies if d is not None), 4) if any(d is not None for d in enemies) else None,
        "min_nearest_enemy": round(min(d for d in enemies if d is not None), 4) if any(d is not None for d in enemies) else None,
        "mean_wall_margin": round(statistics.mean(d for d in walls if d is not None), 4) if any(d is not None for d in walls) else None,
        "mean_displacement": round(statistics.mean(disps), 4),
        "near_zero_displacement_fraction": round(sum(1 for d in disps if d < 0.03) / len(disps), 4),
        "damage_events": len(hit_flags),
    }


def right_wall_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    # Fixed arena interior is local x in [1,18]; x>18 is the right wall band.
    states = rows[:-1]  # exclude post-reset death row
    if not states:
        return {}
    pinned_flags: list[bool] = []
    pinned_actions: list[int] = []
    factors_pinned: list[dict[str, float]] = []
    factors_free: list[dict[str, float]] = []
    for row in states:
        pinned = float((row.get("player") or {}).get("x", 0.0)) - 263.0 > 18.0
        pinned_flags.append(pinned)
        info = row.get("info") or {}
        factors = {
            key: info_number(info, key, 1.0)
            for key in ("move_factor", "window_factor", "coherence_factor", "reward_effective_dt")
        }
        if pinned:
            pinned_actions.append(action_dir(row))
            factors_pinned.append(factors)
        else:
            factors_free.append(factors)
    hits_pinned = hits_free = 0
    for i in range(1, len(states)):
        try:
            hp_change = float((states[i - 1]["player"])["hp"]) - float((states[i]["player"])["hp"])
        except (KeyError, TypeError, ValueError):
            continue
        if hp_change >= 0.25:
            if pinned_flags[i]:
                hits_pinned += 1
            else:
                hits_free += 1

    def factor_mean(items: list[dict[str, float]], key: str) -> float | None:
        return round(statistics.mean(item[key] for item in items), 4) if items else None

    return {
        "steps": len(states),
        "pinned_steps": sum(pinned_flags),
        "pinned_fraction": round(sum(pinned_flags) / len(states), 4),
        "death_local_x": round(float((states[-1]["player"])["x"]) - 263.0, 4) if states else None,
        "hits_while_pinned": hits_pinned,
        "hits_while_free": hits_free,
        "hit_rate_pinned": round(hits_pinned / sum(pinned_flags), 4) if sum(pinned_flags) else None,
        "hit_rate_free": round(hits_free / (len(states) - sum(pinned_flags)), 4) if len(states) > sum(pinned_flags) else None,
        "actions_while_pinned": {
            str(action): count for action, count in sorted(
                ((action, pinned_actions.count(action)) for action in set(pinned_actions)),
                key=lambda item: -item[1],
            )
        },
        "factors_pinned": {key: factor_mean(factors_pinned, key) for key in factors_pinned[0]} if factors_pinned else {},
        "factors_free": {key: factor_mean(factors_free, key) for key in factors_free[0]} if factors_free else {},
    }


def wall_band_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    margins = [wall_margin(row) for row in rows[:-1]]  # exclude post-reset death row
    usable = [m for m in margins if m is not None]
    if not usable:
        return {}
    first = next((i for i, m in enumerate(margins) if m is not None and m < 0.0), None)
    return {
        "steps": len(usable),
        "wall_band_steps": sum(1 for m in usable if m < 0.0),
        "wall_band_fraction": round(sum(1 for m in usable if m < 0.0) / len(usable), 4),
        "first_wall_band_index": first,
        "frames_first_band_to_death": (len(margins) - 1 - first) if first is not None else None,
        "mean_margin": round(statistics.mean(usable), 4),
        "min_margin": round(min(usable), 4),
    }


def wall_entry_events(rows: list[dict[str, Any]], limit: int = 6) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    previous_margin = wall_margin(rows[0]) if rows else None
    for i in range(1, len(rows)):
        margin = wall_margin(rows[i])
        if previous_margin is None or margin is None:
            previous_margin = margin
            continue
        if previous_margin >= 0.0 and margin < 0.0:
            px0, py0 = player_xy(rows[i - 1])
            px1, py1 = player_xy(rows[i])
            try:
                hp_change = float((rows[i - 1]["player"])["hp"]) - float((rows[i]["player"])["hp"])
            except (KeyError, TypeError, ValueError):
                hp_change = 0.0
            events.append({
                "row_index": i,
                "action": action_dir(rows[i]),
                "margin_before": round(previous_margin, 4),
                "margin_after": round(margin, 4),
                "deeper": bool(margin < previous_margin - 0.05),
                "dx": round(px1 - px0, 4),
                "dy": round(py1 - py0, 4),
                "hp_change": round(hp_change, 4),
                "nearest_projectile": projectile_pressure(rows[i])["nearest"],
            })
            if len(events) >= limit:
                break
        previous_margin = margin
    return events


def analyze_episode(eval_episode: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    hits: list[dict[str, Any]] = []
    for i in range(1, len(rows) - 1):
        try:
            prev_hp = float((rows[i - 1]["player"])["hp"])
            hp = float((rows[i]["player"])["hp"])
        except (KeyError, TypeError, ValueError):
            continue
        if prev_hp - hp >= 0.25:
            hits.append(event_record(rows, i, "hit"))
    death_row = next((i for i in range(len(rows) - 1, -1, -1)
                      if (rows[i].get("info") or {}).get("episode_reason") == "death"), None)
    death = (
        event_record(rows, death_row - 1, "death", reset_row=death_row)
        if death_row is not None and death_row > 0
        else None
    )
    timeline = [event_record(rows, i, "frame") for i in range(max(0, len(rows) - 12), len(rows) - 1)]
    return {
        "index": eval_episode["index"],
        "deterministic": bool(eval_episode["deterministic"]),
        "survival_s": eval_episode["survival_s"],
        "reason": eval_episode["reason"],
        "steps": eval_episode["steps"],
        "damage": eval_episode["damage"],
        "hits": hits,
        "death": death,
        "last_3s": last_window(rows),
        "wall_band": wall_band_summary(rows),
        "right_wall": right_wall_summary(rows),
        "wall_entry_events": wall_entry_events(rows),
        "last_11_frames": timeline,
    }


def aggregate(episodes: list[dict[str, Any]]) -> dict[str, Any]:
    dead = [e for e in episodes if e["reason"] == "death"]
    events = [event for e in dead for event in e["hits"]]
    deaths = [e["death"] for e in dead if e["death"] is not None]

    def avg(values: list[float]) -> float | None:
        return round(statistics.mean(values), 4) if values else None

    def source_counts(items: list[dict[str, Any]]) -> dict[str, int]:
        counts: dict[str, int] = {}
        for item in items:
            key = str(item.get("source_guess"))
            counts[key] = counts.get(key, 0) + 1
        return counts

    return {
        "episodes": len(episodes),
        "death_episodes": len(dead),
        "survivors": len(episodes) - len(dead),
        "hit_events": len(events),
        "hit_source_guess": source_counts(events),
        "death_source_guess": source_counts(deaths),
        "hit_nearest_projectile_mean": avg(
            [e["nearest_projectile"] for e in events if e["nearest_projectile"] is not None]
        ),
        "hit_projectile_within_0_6_fraction": round(
            sum(1 for e in events if (e["projectiles_within_0_6"] or 0) > 0) / len(events), 4
        ) if events else None,
        "hit_nearest_enemy_mean": avg([e["nearest_enemy"] for e in events if e["nearest_enemy"] is not None]),
        "hit_wall_margin_mean": avg([e["wall_margin"] for e in events if e["wall_margin"] is not None]),
        "hit_displacement_mean": avg([e["displacement"] for e in events]),
        "hit_direction_change_within_3_fraction": round(
            sum(1 for e in events if e["direction_change_within_3"]) / len(events), 4
        ) if events else None,
        "last_3s_projectile_presence_fraction": avg(
            [e["last_3s"]["steps_with_projectiles"] / e["last_3s"]["steps"]
             for e in dead if e.get("last_3s")]
        ),
        "last_3s_projectile_within_0_6_steps": avg(
            [float(e["last_3s"]["steps_projectile_within_0_6"]) for e in dead if e.get("last_3s")]
        ),
        "last_3s_nearest_enemy_mean": avg(
            [e["last_3s"]["mean_nearest_enemy"] for e in dead if e.get("last_3s") and e["last_3s"]["mean_nearest_enemy"] is not None]
        ),
        "last_3s_wall_margin_mean": avg(
            [e["last_3s"]["mean_wall_margin"] for e in dead if e.get("last_3s") and e["last_3s"]["mean_wall_margin"] is not None]
        ),
        "last_3s_near_zero_displacement_fraction": avg(
            [e["last_3s"]["near_zero_displacement_fraction"] for e in dead if e.get("last_3s")]
        ),
        "wall_band_fraction_mean": avg(
            [e["wall_band"]["wall_band_fraction"] for e in dead if e.get("wall_band")]
        ),
        "frames_first_band_to_death_mean": avg(
            [float(e["wall_band"]["frames_first_band_to_death"])
             for e in dead if e.get("wall_band") and e["wall_band"].get("frames_first_band_to_death") is not None]
        ),
        "death_in_wall_band_fraction": round(
            sum(1 for e in dead if e.get("death") and (e["death"].get("wall_margin") or 0.0) < 0.0) / len(dead), 4
        ) if dead else None,
        "wall_entry_events": sum(len(e.get("wall_entry_events") or []) for e in dead),
        "wall_entry_deeper_fraction": round(
            sum(1 for e in dead for event in e.get("wall_entry_events", []) if event["deeper"])
            / max(1, sum(len(e.get("wall_entry_events") or []) for e in dead)), 4
        ),
        "wall_entry_with_hit_fraction": round(
            sum(1 for e in dead for event in e.get("wall_entry_events", []) if event["hp_change"] >= 0.25)
            / max(1, sum(len(e.get("wall_entry_events") or []) for e in dead)), 4
        ),
        "right_wall": {
            "pinned_steps": sum(e.get("right_wall", {}).get("pinned_steps", 0) for e in dead),
            "steps": sum(e.get("right_wall", {}).get("steps", 0) for e in dead),
            "pinned_fraction": round(
                sum(e.get("right_wall", {}).get("pinned_steps", 0) for e in dead)
                / max(1, sum(e.get("right_wall", {}).get("steps", 0) for e in dead)), 4
            ),
            "death_local_x": [e.get("right_wall", {}).get("death_local_x") for e in dead],
            "hits_while_pinned": sum(e.get("right_wall", {}).get("hits_while_pinned", 0) for e in dead),
            "hits_while_free": sum(e.get("right_wall", {}).get("hits_while_free", 0) for e in dead),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--eval-json", type=Path, required=True)
    parser.add_argument("--replay-root", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    eval_payload = json.loads(args.eval_json.read_text(encoding="utf-8"))
    episodes = eval_payload["episodes"]
    replay_files = [p for p in sorted(args.replay_root.glob("episode_*.jsonl")) if p.stat().st_size > 0]
    if len(replay_files) != len(episodes):
        raise SystemExit(f"replay/episode count mismatch: {len(replay_files)} vs {len(episodes)}")

    analyzed = [
        analyze_episode(episode, load_rows(path))
        for episode, path in zip(episodes, replay_files)
    ]
    det = [e for e in analyzed if e["deterministic"]]
    smp = [e for e in analyzed if not e["deterministic"]]

    out = {
        "schema": 1,
        "title": "ADR-059 formal eval death frame diagnosis",
        "method": "read-only replay only; hit = adjacent-frame hp drop >=0.25 excluding post-reset death row; death state uses pre-reset final row; source_guess is distance heuristic (projectile<=0.55, enemy<=0.85), not engine event truth",
        "eval_json": str(args.eval_json),
        "replay_root": str(args.replay_root),
        "aggregate": {
            "all": aggregate(analyzed),
            "deterministic": aggregate(det),
            "sampled": aggregate(smp),
        },
        "episodes": analyzed,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "out": str(args.out),
        "all": out["aggregate"]["all"]["hit_source_guess"],
        "death": out["aggregate"]["all"]["death_source_guess"],
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
