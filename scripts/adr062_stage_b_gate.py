"""ADR-062 stage B-prime verdict: evaluate the pre-registered gate explicitly.

Read-only. Consumes the existing read-only diagnosis JSONs and writes a compact
verdict artifact. No TCP, no game control, no training.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
A = ROOT / "artifacts"


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path,
                        default=A / "adr062_threat_fix" / "adr062_stage_b_prime_verdict.json")
    args = parser.parse_args()

    baseline = load(A / "ppo_no_roll_1000ep_coherence" / "s3_eval_final_20ep.json")
    geometry = load(A / "adr060_wall_escape" / "s3_eval_wall_escape_20ep.json")
    treatment = load(A / "adr062_threat_fix" / "s3_eval_20ep.json")
    ab = load(A / "adr062_threat_fix" / "adr062_stage_b_prime_ab_diagnosis.json")
    threat = load(A / "adr062_threat_fix" / "adr062_stage_b_prime_threat_diagnosis.json")
    damage = load(A / "adr062_threat_fix" / "adr062_stage_b_prime_damage_vs_geometry.json")

    base_agg = ab["baseline"]["aggregate"]
    treat_agg = ab["treatment"]["aggregate"]
    base_hits = int(base_agg["det_hits"]) + int(base_agg["smp_hits"])
    treat_hits = int(treat_agg["det_hits"]) + int(treat_agg["smp_hits"])
    det_med_base = float(baseline["det_median_survival"])
    det_med_geo = float(geometry["det_median_survival"])
    det_med_treat = float(treatment["det_median_survival"])
    gain_base = det_med_treat / det_med_base - 1.0
    gain_geo = det_med_treat / det_med_geo - 1.0

    tag = threat["aggregate"]
    probe = threat["raw_shape_probe"]
    g_free = int(damage["baseline"]["free_hits"]["count"])
    t_free = int(damage["treatment"]["free_hits"]["count"])
    g_risk = float(damage["baseline"]["remap_risk"]["hit_within_1_2_3_ratio"])
    t_risk = float(damage["treatment"]["remap_risk"]["hit_within_1_2_3_ratio"])

    checks = {
        "threat_semantics_active": bool(
            tag["steps_with_bullets_near"] > 0
            and tag["steps_with_nearest_bullet"] > 0
            and probe["rows_lost_with_live_raw_shape"] == 0
        ),
        "total_hits_down_vs_baseline": treat_hits < base_hits,
        "det_median_gain_ge_30pct_vs_baseline": gain_base >= 0.30,
    }
    info = {
        "det_median_gain_positive_vs_baseline": gain_base > 0,
        "det_median_gain_positive_vs_geometry": gain_geo > 0,
        "free_hits_not_worse_than_geometry": t_free <= g_free,
        "remap_risk_not_worse_than_geometry": t_risk <= g_risk,
    }
    result = {
        "stage": "ADR-062 stage B-prime verdict",
        "method": "read-only verdict from existing diagnosis JSONs; no TCP/game/training",
        "metrics": {
            "total_hits_baseline": base_hits,
            "total_hits_treatment": treat_hits,
            "det_median_baseline": det_med_base,
            "det_median_geometry": det_med_geo,
            "det_median_treatment": det_med_treat,
            "det_median_gain_vs_baseline": round(gain_base, 4),
            "det_median_gain_vs_geometry": round(gain_geo, 4),
            "threat_steps_with_bullets_near": tag["steps_with_bullets_near"],
            "threat_steps_with_nearest_bullet": tag["steps_with_nearest_bullet"],
            "raw_shape_rows_lost": probe["rows_lost_with_live_raw_shape"],
            "free_hits_geometry": g_free,
            "free_hits_treatment": t_free,
            "remap_risk_geometry": g_risk,
            "remap_risk_treatment": t_risk,
        },
        "checks": checks,
        "informational": info,
        "pass": all(checks.values()),
        "notes": [
            "ADR-062 B-prime validates threat semantics but does not pass the pre-registered outcome gate.",
            "Do not start Stage C or change reward/ent_coef without a new decision.",
        ],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"pass": result["pass"], "metrics": result["metrics"]}, ensure_ascii=False))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
