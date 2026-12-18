r"""Read-only diagnosis of spatial rigidity and time-dependent threat growth.

Runs on archived eval replays. No TCP, no training, no production changes.
Writes a JSON report; never modifies replay files or prior evidence.
"""

from __future__ import annotations

import argparse
import collections
import glob
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def _items(v: Any) -> list[dict[str, Any]]:
    if isinstance(v, list):
        return v
    if isinstance(v, dict):
        return list(v.get("items", []))
    return []


def _cells(rows: list[dict[str, Any]]) -> set[tuple[int, int]]:
    out: set[tuple[int, int]] = set()
    for r in rows:
        p, b = r["player"], r["room"]
        out.add((int(p["x"] - b["base_x"]), int(p["y"] - b["base_y"])))
    return out


def entropy(counts: collections.Counter[int]) -> float:
    total = sum(counts.values())
    if not total:
        return 0.0
    return -sum((v / total) * math.log(v / total) for v in counts.values())


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True, help="eval sessions root (glob */episode_*.jsonl)")
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()

    files = sorted(glob.glob(str(ROOT / args.root / "*" / "episode_*.jsonl")))
    if not files:
        files = sorted(glob.glob(str(ROOT / args.root / "episode_*.jsonl")))
    eps: list[list[dict[str, Any]]] = []
    for f in files:
        rows = [json.loads(l) for l in Path(f).read_text(encoding="utf-8").splitlines() if l.strip()]
        if rows:
            eps.append(rows)

    report: dict[str, Any] = {"replay_root": args.root, "episodes": len(eps), "files": len(files)}
    if not eps:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return 1

    # Spatial rigidity: cells visited per episode and cross-episode overlap.
    sets = [_cells(rows) for rows in eps]
    uniq_ratio = [len(s) / max(len(r), 1) for s, r in zip(sets, eps)]
    jac: list[float] = []
    for i in range(len(sets)):
        for j in range(i + 1, len(sets)):
            jac.append(len(sets[i] & sets[j]) / max(len(sets[i] | sets[j]), 1))
    centroids = [
        (float(np.mean([x for x, _ in s])), float(np.mean([y for _, y in s])))
        for s in sets if s
    ]
    spreads = [
        float(np.mean([math.hypot(x - cx, y - cy) for x, y in s]))
        for s, (cx, cy) in zip(sets, centroids) if s
    ]
    report["spatial_rigidity"] = {
        "unique_cells_per_step_mean": round(float(np.mean(uniq_ratio)), 4),
        "unique_cells_mean": round(float(np.mean([len(s) for s in sets])), 1),
        "cross_episode_jaccard_mean": round(float(np.mean(jac)), 4),
        "cross_episode_jaccard_median": round(float(np.median(jac)), 4),
        "centroid_x_mean": round(float(np.mean([c[0] for c in centroids])), 2),
        "centroid_y_mean": round(float(np.mean([c[1] for c in centroids])), 2),
        "spread_mean": round(float(np.mean(spreads)), 3),
        "interpretation": "low unique-cell ratio + high cross-episode Jaccard = "
                          "same local path every episode",
    }

    # Action-level rigidity: modal action share in normalised time buckets.
    buckets: dict[int, collections.Counter[int]] = collections.defaultdict(collections.Counter)
    for rows in eps:
        t0, t1 = rows[0]["t"], rows[-1]["t"]
        span = max(t1 - t0, 1e-6)
        for r in rows:
            b = min(9, max(0, int((r["t"] - t0) / span * 10)))
            buckets[b][int(r["action"][0])] += 1
    modal = [c.most_common(1)[0][1] / sum(c.values()) for c in buckets.values()]
    report["action_rigidity"] = {
        "modal_action_share_by_time_bucket": [round(v, 4) for v in modal],
        "mean": round(float(np.mean(modal)), 4),
        "uniform_reference": 1 / 9,
    }

    # Time-dependent threat: projectile count and nearest enemy distance early vs late.
    halves: dict[str, dict[str, list[float]]] = {
        "early": {"projectiles": [], "enemy_dist": [], "actions": collections.Counter()},
        "late": {"projectiles": [], "enemy_dist": [], "actions": collections.Counter()},
    }
    for rows in eps:
        n = len(rows)
        for i, r in enumerate(rows):
            half = "early" if i < n // 2 else "late"
            h = halves[half]
            h["projectiles"].append(len(_items(r.get("projectiles"))))
            p = r["player"]
            ds = [
                math.hypot(float(e["x"]) - float(p["x"]), float(e["y"]) - float(p["y"]))
                for e in _items(r.get("enemies")) if "x" in e and "y" in e
            ]
            if ds:
                h["enemy_dist"].append(min(ds))
            h["actions"][int(r["action"][0])] += 1
    out: dict[str, Any] = {}
    for half, d in halves.items():
        out[half] = {
            "projectiles_mean": round(float(np.mean(d["projectiles"])), 3),
            "nearest_enemy_mean": round(float(np.mean(d["enemy_dist"])), 3),
            "nearest_enemy_median": round(float(np.median(d["enemy_dist"])), 3),
            "action_entropy": round(entropy(d["actions"]), 4),
            "action_modal_share": round(
                d["actions"].most_common(1)[0][1] / max(sum(d["actions"].values()), 1), 4),
        }
    report["threat_growth"] = out
    report["threat_growth"]["projectile_delta_pct"] = round(
        (out["late"]["projectiles_mean"] / max(out["early"]["projectiles_mean"], 1e-6) - 1) * 100, 2
    )

    reasons = collections.Counter(rows[-1]["info"].get("episode_reason") for rows in eps)
    report["end_reasons"] = dict(reasons)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "action_rigidity"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
