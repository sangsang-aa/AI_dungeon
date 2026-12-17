#!/usr/bin/env python3
"""Offline diagnosis: short direction runs, direction changes, and damage.

Reads recorded JSONL step files only. No TCP, no game control, no reward change.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
from pathlib import Path
from typing import Any, Iterable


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


def action_dir(row: dict[str, Any]) -> int:
    action = row.get("action") or [0]
    try:
        return int(action[0])
    except (TypeError, ValueError, IndexError):
        return 0


def quantize_angle(dx: float, dy: float) -> int | None:
    if math.hypot(dx, dy) < 0.05:
        return None
    angle = math.atan2(dy, dx)
    return round(angle / (math.pi / 4.0)) % 8


def reversal_between(v0: tuple[float, float], v1: tuple[float, float]) -> bool:
    n0 = math.hypot(*v0)
    n1 = math.hypot(*v1)
    if n0 < 0.05 or n1 < 0.05:
        return False
    cosine = (v0[0] * v1[0] + v0[1] * v1[1]) / (n0 * n1)
    return cosine < -0.5


def damage_series(rows: list[dict[str, Any]]) -> list[float]:
    damage = [0.0] * len(rows)
    for i in range(1, len(rows)):
        try:
            prev_hp = float(rows[i - 1]["player"]["hp"])
            hp = float(rows[i]["player"]["hp"])
        except (KeyError, TypeError, ValueError):
            continue
        delta = prev_hp - hp
        if delta > 0:
            damage[i] = min(delta, 3.0)
    return damage


def run_events(actions: list[int]) -> list[dict[str, int]]:
    events: list[dict[str, int]] = []
    i = 0
    n = len(actions)
    while i < n:
        if actions[i] == 0:
            i += 1
            continue
        direction = actions[i]
        start = i
        j = i + 1
        while j < n and actions[j] == direction:
            j += 1
        end = j - 1
        next_idx = j
        while next_idx < n and actions[next_idx] == 0:
            next_idx += 1
        events.append(
            {
                "start": start,
                "end": end,
                "next_idx": next_idx,
                "length": end - start + 1,
            }
        )
        i = j
    return events


def mean_or_none(values: Iterable[float]) -> float | None:
    values = list(values)
    if not values:
        return None
    return round(sum(values) / len(values), 6)


def median_or_none(values: Iterable[float]) -> float | None:
    values = list(values)
    if not values:
        return None
    return round(statistics.median(values), 6)


def analyze_session(
    root: Path,
    label: str,
    episode_min: int | None = None,
    episode_max: int | None = None,
) -> dict[str, Any]:
    files = sorted(root.glob("episode_*.jsonl"))
    if episode_min is not None or episode_max is not None:
        selected = []
        for path in files:
            try:
                number = int(path.stem.split("_")[-1])
            except (ValueError, IndexError):
                continue
            if episode_min is not None and number < episode_min:
                continue
            if episode_max is not None and number > episode_max:
                continue
            selected.append(path)
        files = selected
    all_events: list[dict[str, int]] = []
    step_run_len: list[int] = []
    step_window: list[float] = []
    step_reward: list[float] = []
    step_damage: list[float] = []
    step_coherence: list[float | None] = []
    step_coherence_factor: list[float] = []
    hit_change_distances: list[int] = []
    damage_run_lengths: list[int] = []
    reversals = 0
    moving_transitions = 0
    episodes = 0
    steps = 0

    for path in files:
        rows = load_rows(path)
        if not rows:
            continue
        episodes += 1
        damage = damage_series(rows)
        actions = [action_dir(row) for row in rows]
        events = run_events(actions)
        offset = len(step_damage)
        all_events.extend(
            {**event, "start": event["start"] + offset, "end": event["end"] + offset, "next_idx": event["next_idx"] + offset}
            for event in events
        )

        local_run_len = [0] * len(rows)
        for event in events:
            for idx in range(event["start"], event["end"] + 1):
                local_run_len[idx] = event["length"]

        positions: list[tuple[float, float]] = []
        for row in rows:
            try:
                positions.append((float(row["player"]["x"]), float(row["player"]["y"])))
            except (KeyError, TypeError, ValueError):
                positions.append((0.0, 0.0))

        coherence: list[float | None] = [None] * len(rows)
        window = 8
        for i in range(1, len(rows)):
            sum_x = 0.0
            sum_y = 0.0
            sum_mag = 0.0
            for j in range(max(1, i - window + 1), i + 1):
                dx = positions[j][0] - positions[j - 1][0]
                dy = positions[j][1] - positions[j - 1][1]
                mag = math.hypot(dx, dy)
                if mag <= 0:
                    continue
                sum_x += dx / mag
                sum_y += dy / mag
                sum_mag += 1.0
            if sum_mag > 0:
                coherence[i] = math.hypot(sum_x, sum_y) / sum_mag
        step_coherence.extend(coherence)

        for i in range(1, len(rows)):
            v0 = (positions[i][0] - positions[i - 1][0], positions[i][1] - positions[i - 1][1])
            if i + 1 < len(rows):
                v1 = (positions[i + 1][0] - positions[i][0], positions[i + 1][1] - positions[i][1])
                if math.hypot(*v0) >= 0.05 and math.hypot(*v1) >= 0.05:
                    moving_transitions += 1
                    if reversal_between(v0, v1):
                        reversals += 1

        last_change_by_step: list[int | None] = [None] * len(rows)
        prev_nonzero: int | None = None
        for i, action in enumerate(actions):
            if action != 0 and prev_nonzero is not None and action != prev_nonzero:
                last_change_by_step[i] = i
            last_change_by_step[i] = last_change_by_step[i] if last_change_by_step[i] is not None else (last_change_by_step[i - 1] if i > 0 else None)
            if action != 0:
                prev_nonzero = action

        for i, row in enumerate(rows):
            info = row.get("info") or {}
            try:
                window = float(info.get("window_factor", info.get("move_factor", 1.0)))
            except (TypeError, ValueError):
                window = 1.0
            try:
                coh_factor = float(info.get("coherence_factor", 1.0))
            except (TypeError, ValueError):
                coh_factor = 1.0
            try:
                reward = float(row.get("reward", 0.0))
            except (TypeError, ValueError):
                reward = 0.0
            step_run_len.append(local_run_len[i])
            step_window.append(window)
            step_coherence_factor.append(coh_factor)
            step_reward.append(reward)
            step_damage.append(damage[i])
            if damage[i] > 0:
                damage_run_lengths.append(local_run_len[i])
                change_idx = last_change_by_step[i]
                if change_idx is not None:
                    dist = i - change_idx
                    if dist >= 0:
                        hit_change_distances.append(dist)
        steps += len(rows)

    def hit_within(events_subset: list[dict[str, int]], window: int) -> dict[str, Any]:
        hits = 0
        damage_sum = 0.0
        for event in events_subset:
            idx = event["next_idx"]
            if idx >= len(step_damage) or idx >= steps:
                continue
            window_damage = sum(step_damage[idx : idx + window])
            if window_damage > 0:
                hits += 1
            damage_sum += window_damage
        return {
            "events": len(events_subset),
            "hit_rate": round(hits / len(events_subset), 6) if events_subset else None,
            "mean_damage": round(damage_sum / len(events_subset), 6) if events_subset else None,
        }

    short = [event for event in all_events if 0 < event["length"] <= 3]
    medium = [event for event in all_events if 4 <= event["length"] <= 7]
    long = [event for event in all_events if event["length"] >= 8]
    short_steps = [i for i, length in enumerate(step_run_len) if 0 < length <= 3]
    long_steps = [i for i, length in enumerate(step_run_len) if length >= 8]

    def coherence_bucket(name: str, indices: list[int]) -> dict[str, Any]:
        usable = [i for i in indices if step_coherence[i] is not None]
        result: dict[str, Any] = {
            "name": name,
            "steps": len(usable),
            "share": round(len(usable) / steps, 6) if steps else None,
            "coherence": mean_or_none(step_coherence[i] for i in usable),
            "window_factor": mean_or_none(step_window[i] for i in usable),
            "coherence_factor": mean_or_none(step_coherence_factor[i] for i in usable),
            "reward": mean_or_none(step_reward[i] for i in usable),
            "hit_rate": round(sum(step_damage[i] > 0 for i in usable) / len(usable), 6) if usable else None,
        }
        return result

    coherence_values = [value for value in step_coherence if value is not None]
    coherence_section = {
        "mean": mean_or_none(coherence_values),
        "median": median_or_none(coherence_values),
        "short_run_mean": mean_or_none(step_coherence[i] for i in short_steps if step_coherence[i] is not None),
        "long_run_mean": mean_or_none(step_coherence[i] for i in long_steps if step_coherence[i] is not None),
        "buckets": [
            coherence_bucket("coherence_lt_0_3", [i for i, value in enumerate(step_coherence) if value is not None and value < 0.3]),
            coherence_bucket("coherence_0_3_to_0_6", [i for i, value in enumerate(step_coherence) if value is not None and 0.3 <= value < 0.6]),
            coherence_bucket("coherence_ge_0_6", [i for i, value in enumerate(step_coherence) if value is not None and value >= 0.6]),
        ],
    }

    return {
        "label": label,
        "root": str(root),
        "episodes": episodes,
        "steps": steps,
        "direction_change_events": len(all_events),
        "median_action_run_length": median_or_none(event["length"] for event in all_events),
        "run_length_le_3_fraction": round(len(short) / len(all_events), 6) if all_events else None,
        "steps_in_run_le_3_fraction": round(len(short_steps) / steps, 6) if steps else None,
        "reversal_rate_gt120deg": round(reversals / moving_transitions, 6) if moving_transitions else None,
        "damage_events": len(hit_change_distances),
        "damage_events_with_change_within_3_steps": sum(1 for dist in hit_change_distances if dist <= 3),
        "damage_events_change_within_3_fraction": round(
            sum(1 for dist in hit_change_distances if dist <= 3) / len(hit_change_distances), 6
        ) if hit_change_distances else None,
        "median_action_run_length_at_damage": median_or_none(damage_run_lengths),
        "short_run_vs_long": {
            "short_step_hit_rate": round(sum(step_damage[i] > 0 for i in short_steps) / len(short_steps), 6) if short_steps else None,
            "long_step_hit_rate": round(sum(step_damage[i] > 0 for i in long_steps) / len(long_steps), 6) if long_steps else None,
            "short_window_factor": mean_or_none(step_window[i] for i in short_steps),
            "long_window_factor": mean_or_none(step_window[i] for i in long_steps),
            "short_reward": mean_or_none(step_reward[i] for i in short_steps),
            "long_reward": mean_or_none(step_reward[i] for i in long_steps),
        },
        "hit_after_change": {
            "all_change_events": hit_within(all_events, 3),
            "short_runs": hit_within(short, 3),
            "medium_runs": hit_within(medium, 3),
            "long_runs": hit_within(long, 3),
        },
        "direction_coherence_8": coherence_section,
        "reward_factor": {
            "window_mean": mean_or_none(step_window),
            "coherence_mean": mean_or_none(step_coherence_factor),
            "fraction_coherence_below_1": round(
                sum(1 for value in step_coherence_factor if value < 1.0) / len(step_coherence_factor), 6
            ) if step_coherence_factor else None,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--root",
        action="append",
        nargs=2,
        metavar=("LABEL", "PATH"),
        help="Repeatable label + replay directory pair",
    )
    parser.add_argument(
        "--episode-range",
        nargs=2,
        type=int,
        metavar=("MIN", "MAX"),
        help="Optional inclusive episode-file number range, applied to every root",
    )
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    roots = args.root or [
        ["adr057_anticamp", "artifacts/ppo_no_roll_1000ep_anticamp/sessions/20261217_161955_866981"],
        ["adr058_antipace_current", "artifacts/ppo_no_roll_1000ep_antipace/sessions/20261217_200034_213981"],
    ]
    ep_min, ep_max = args.episode_range if args.episode_range else (None, None)
    sessions = [
        analyze_session(Path(label_path[1]), label_path[0], ep_min, ep_max)
        for label_path in roots
    ]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {
                "schema": 1,
                "title": "Direction-run / damage diagnosis",
                "method": "offline replay only; action run = consecutive identical nonzero move direction; damage = adjacent-frame hp drop; hit-after-change uses 3 steps after next nonzero direction change",
                "sessions": sessions,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(json.dumps({"out": str(out), "sessions": len(sessions)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
