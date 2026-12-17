"""ADR-060 stage 1: compare baseline vs wall-escape 20-episode A/B replays.

Read-only. No TCP, no game control, no reward/obs change. Consumes the two
formal eval JSONs and their JSONL sessions; reports pinned fraction, wall hits,
applied remaps and DET collapse metrics alongside the pre-registered gate.
"""

from __future__ import annotations

import argparse
import json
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


def replay_files(root: Path) -> list[Path]:
    candidates = [p for p in sorted(root.rglob("episode_*.jsonl")) if p.stat().st_size > 0]
    if not candidates:
        raise SystemExit(f"no non-empty episode_*.jsonl under {root}")
    return candidates


def original_move(row: dict[str, Any]) -> int:
    action = row.get("action") or []
    try:
        return int(action[0]) if action else 0
    except (TypeError, ValueError):
        return 0


def effective_move(row: dict[str, Any]) -> int:
    info = row.get("info") or {}
    value = info.get("wall_escape_effective_move")
    if value is None:
        return original_move(row)
    try:
        return int(value)
    except (TypeError, ValueError):
        return original_move(row)


def step_rows(path: Path) -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if rows and (rows[-1].get("info") or {}).get("episode_reason") == "death":
        rows = rows[:-1]  # drop the reset row
    return rows


def episode_metrics(rows: list[dict[str, Any]], deterministic: bool) -> dict[str, Any]:
    moves_orig = [original_move(r) for r in rows]
    moves_eff = [effective_move(r) for r in rows]
    pinned = []
    near = []
    hits = []
    hits_pinned = []
    applied = 0
    for i, row in enumerate(rows):
        player = row.get("player") or {}
        room = row.get("room") or {}
        local_x = float(player.get("x", 0)) - float(room.get("base_x", 0))
        is_pinned = local_x > 18.0
        dist = wall_distance(row)
        is_near = (dist is not None and dist <= NEAR_WALL_DIST) or bool(
            (row.get("info") or {}).get("near_wall", False)
        )
        pinned.append(is_pinned)
        near.append(is_near)
        applied += int(bool((row.get("info") or {}).get("wall_escape_applied", False)))
        if i > 0:
            prev_hp = float((rows[i - 1].get("player") or {}).get("hp", 0.0))
            hp = float(player.get("hp", 0.0))
            if prev_hp - hp >= 0.25:
                hits.append(1)
                hits_pinned.append(int(is_pinned))
            else:
                hits.append(0)
                hits_pinned.append(0)
        else:
            hits.append(0)
            hits_pinned.append(0)

    n = max(1, len(rows))
    counts = Counter(moves_orig)
    changes = sum(1 for i in range(1, len(moves_orig)) if moves_orig[i] != moves_orig[i - 1])
    eff_counts = Counter(moves_eff)
    eff_changes = sum(1 for i in range(1, len(moves_eff)) if moves_eff[i] != moves_eff[i - 1])
    return {
        "deterministic": deterministic,
        "steps": len(rows),
        "pinned_fraction": round(sum(pinned) / n, 4),
        "near_wall_fraction": round(sum(near) / n, 4),
        "wall_escape_applied_steps": applied,
        "hit_count": sum(hits),
        "hits_while_pinned": sum(hits_pinned),
        "single_action_ratio": round(max(counts.values()) / n, 4),
        "action_change_count": changes,
        "effective_single_action_ratio": round(max(eff_counts.values()) / n, 4),
        "effective_action_change_count": eff_changes,
    }


def aggregate(episodes: list[dict[str, Any]]) -> dict[str, Any]:
    det = [e for e in episodes if e["deterministic"]]
    smp = [e for e in episodes if not e["deterministic"]]

    def mean(key: str, rows: list[dict[str, Any]]) -> float:
        return round(statistics.mean(float(e[key]) for e in rows), 4) if rows else 0.0

    def total(key: str, rows: list[dict[str, Any]]) -> int:
        return int(sum(int(e[key]) for e in rows))

    return {
        "episodes": len(episodes),
        "det_episodes": len(det),
        "smp_episodes": len(smp),
        "det_pinned_fraction": mean("pinned_fraction", det),
        "smp_pinned_fraction": mean("pinned_fraction", smp),
        "det_near_wall_fraction": mean("near_wall_fraction", det),
        "det_wall_escape_applied_steps": total("wall_escape_applied_steps", det),
        "smp_wall_escape_applied_steps": total("wall_escape_applied_steps", smp),
        "det_hits": total("hit_count", det),
        "det_wall_hits": sum(int(e["hits_while_pinned"]) for e in det),
        "smp_hits": total("hit_count", smp),
        "smp_wall_hits": sum(int(e["hits_while_pinned"]) for e in smp),
        "det_single_action_ratio": mean("single_action_ratio", det),
        "det_action_change_count": mean("action_change_count", det),
        "det_effective_single_action_ratio": mean("effective_single_action_ratio", det),
    }


def summarize(label: str, eval_json: Path, replay_root: Path) -> dict[str, Any]:
    payload = load_json(eval_json)
    files = replay_files(replay_root)
    if len(files) != len(payload["episodes"]):
        raise SystemExit(
            f"{label}: replay files {len(files)} != eval episodes {len(payload['episodes'])}"
        )
    episodes = []
    for spec, path in zip(payload["episodes"], files):
        metrics = episode_metrics(step_rows(path), bool(spec["deterministic"]))
        metrics["index"] = spec["index"]
        metrics["survival_s"] = spec["survival_s"]
        metrics["move_entropy"] = spec["move_entropy"]
        episodes.append(metrics)
    agg = aggregate(episodes)
    agg.update(
        {
            "label": label,
            "eval_json": str(eval_json),
            "replay_root": str(replay_root),
            "det_mean_survival": payload["det_mean_survival"],
            "det_median_survival": payload["det_median_survival"],
            "det_max_survival": result_max(payload, True),
            "det_move_entropy": payload["det_move_entropy"],
            "smp_mean_survival": payload["smp_mean_survival"],
            "death_rate": payload["death_rate"],
            "frozen_split": payload["frozen_split"],
            "escape_source": payload["escape_source"],
            "room_escape_count": payload["room_escape_count"],
            "reconnects": payload["flow"]["reconnects"],
            "nonfinite_obs_fields": payload["nonfinite_obs_fields"],
        }
    )
    return {"aggregate": agg, "episodes": episodes}


def result_max(payload: dict[str, Any], deterministic: bool) -> float:
    values = [
        float(e["survival_s"])
        for e in payload["episodes"]
        if bool(e["deterministic"]) == deterministic
    ]
    return round(max(values), 4) if values else 0.0


def gate(baseline: dict[str, Any], treatment: dict[str, Any]) -> dict[str, Any]:
    b, t = baseline["aggregate"], treatment["aggregate"]
    det_med_gain = t["det_median_survival"] / max(1e-9, b["det_median_survival"]) - 1.0
    smp_change = t["smp_mean_survival"] / max(1e-9, b["smp_mean_survival"]) - 1.0
    wall_hit_change = (
        t["det_wall_hits"] / max(1, b["det_wall_hits"]) - 1.0
    )
    checks = {
        "det_median_gain_ge_30pct": {
            "pass": det_med_gain >= 0.30,
            "detail": round(det_med_gain, 4),
        },
        "det_pinned_fraction_lt_20pct": {
            "pass": t["det_pinned_fraction"] < 0.20,
            "detail": t["det_pinned_fraction"],
        },
        "det_wall_hits_down_gt_50pct": {
            "pass": wall_hit_change <= -0.50,
            "detail": round(wall_hit_change, 4),
        },
        "smp_degradation_le_10pct": {
            "pass": smp_change >= -0.10,
            "detail": round(smp_change, 4),
        },
    }
    return {
        "checks": checks,
        "pass": all(v["pass"] for v in checks.values()),
        "notes": [
            "Stage 1 is action-semantics diagnosis only; pass does not validate obs design.",
            "det_single_action_ratio / action_change_count are reported but not hard gates.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline-json", type=Path, required=True)
    parser.add_argument("--baseline-replays", type=Path, required=True)
    parser.add_argument("--treatment-json", type=Path, required=True)
    parser.add_argument("--treatment-replays", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    baseline = summarize("baseline", args.baseline_json, args.baseline_replays)
    treatment = summarize("wall_escape_on", args.treatment_json, args.treatment_replays)
    verdict = gate(baseline, treatment)
    result = {
        "stage": "ADR-060 stage 1 action-semantics A/B",
        "method": "read-only replay analysis; no TCP, no reward/obs/action change",
        "baseline": baseline,
        "treatment": treatment,
        "pre_registered_gate": verdict,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8")

    b, t = baseline["aggregate"], treatment["aggregate"]
    print(f"baseline det_median={b['det_median_survival']} pinned={b['det_pinned_fraction']} "
          f"wall_hits={b['det_wall_hits']}")
    print(f"on       det_median={t['det_median_survival']} pinned={t['det_pinned_fraction']} "
          f"wall_hits={t['det_wall_hits']} applied={t['det_wall_escape_applied_steps']}")
    print(f"gate_pass={verdict['pass']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
