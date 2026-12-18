r"""ADR-078 stage 0 offline smoke: v3 + offline DAgger round 3 relabel.

Verifies:
- ADR-077 eval replays (20 eps / 5017 rows) relabel under obs v3;
- all three relabel roots (ADR-075 + ADR-076 + ADR-077) load and total 60 eps;
- labels are valid Dir8 and match RuleBot recomputation; agreement with the
  recorded policy action is low (DAgger correction signal);
- bc_train wires repeated --bot-relabel-root (action=append) and iterates;
- old evidence SHA256 unchanged.
No TCP, no training, no game control.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.bc_data import (  # noqa: E402
    N_ACTIONS,
    episode_files,
    load_bot_relabel_dataset,
    reconstruct_raw,
)
from etg_gym.rule_bot import RuleBot  # noqa: E402

OUT = ROOT / "artifacts" / "adr078_dagger_v3_round3" / "stage0_smoke.json"
ROOT_R1 = ROOT / "artifacts" / "adr075_obs_v3" / "sessions" / "eval_20ep"
ROOT_R2 = ROOT / "artifacts" / "adr076_dagger_v3" / "sessions" / "eval_20ep"
ROOT_R3 = ROOT / "artifacts" / "adr077_dagger_v3_round2" / "sessions" / "eval_20ep"
OLD_EVIDENCE = [
    ROOT / "artifacts" / "adr077_dagger_v3_round2" / "bc_eval_20ep.json",
    ROOT / "artifacts" / "adr077_dagger_v3_round2" / "bc_train_evidence.json",
    ROOT / "artifacts" / "adr077_dagger_v3_round2" / "stage0_smoke.json",
    ROOT / "artifacts" / "adr076_dagger_v3" / "bc_eval_20ep.json",
    ROOT / "artifacts" / "adr075_obs_v3" / "bc_eval_20ep.json",
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: Any) -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    old_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}

    eps3 = load_bot_relabel_dataset(ROOT_R3, obs_version="v3")
    files3 = episode_files(ROOT_R3)
    src_rows = sum(sum(1 for l in f.open(encoding="utf-8") if l.strip()) for f in files3)
    steps3 = sum(int(e["steps"]) for e in eps3)
    check("round3_relabel_loaded",
          len(eps3) == 20 and len(files3) == 20 and steps3 == src_rows and steps3 == 5017,
          {"episodes": len(eps3), "steps": steps3, "source_rows": src_rows})

    if eps3:
        acts = np.concatenate([e["actions"] for e in eps3])
        obs0 = eps3[0]["obs"]
        shapes_ok = (obs0["grid"].shape[1:] == (4, 64, 64)
                     and obs0["scalars"].shape[1:] == (16,)
                     and obs0["rays"].shape[1:] == (80,))
        act_ok = bool(((acts >= 0) & (acts < N_ACTIONS)).all())
        check("round3_obs_and_actions_valid",
              shapes_ok and act_ok
              and all(bool(np.isfinite(obs0[k]).all()) for k in ("grid", "scalars", "rays")),
              {"shapes": {k: list(obs0[k].shape) for k in ("grid", "scalars", "rays")},
               "actions_unique": sorted(set(acts.tolist()))})

        first_row = json.loads(
            [l for l in files3[0].read_text(encoding="utf-8").splitlines() if l.strip()][0]
        )
        bot_label = RuleBot().select(reconstruct_raw(first_row))
        check("round3_label_matches_rulebot",
              int(eps3[0]["actions"][0]) == int(bot_label),
              {"dataset_label": int(eps3[0]["actions"][0]), "recomputed": int(bot_label)})

        recorded = []
        for path in files3:
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    recorded.append(int(json.loads(line)["action"][0]))
        agree = float(np.mean(np.asarray(recorded) == acts))
        check("round3_disagrees_with_policy_replay", agree < 0.35,
              {"agreement": round(agree, 4), "n": int(len(acts))})

    eps1 = load_bot_relabel_dataset(ROOT_R1, obs_version="v3")
    eps2 = load_bot_relabel_dataset(ROOT_R2, obs_version="v3")
    all_eps = eps1 + eps2 + eps3
    total_eps = len(all_eps)
    total_steps = sum(int(e["steps"]) for e in all_eps)
    check("three_relabel_roots_combined",
          total_eps == 60 and total_steps == 13574,
          {"episodes": total_eps, "steps": total_steps,
           "per_root": [len(eps1), len(eps2), len(eps3)]})

    train_src = (ROOT / "scripts" / "bc_train.py").read_text(encoding="utf-8")
    src_checks = {
        "relabel_flag_repeatable":
            'action="append"' in train_src and '"--bot-relabel-root"' in train_src,
        "relabel_loop": "for relabel_root in args.bot_relabel_root:" in train_src,
        "relabel_loader_v3":
            "load_bot_relabel_dataset(relabel_root, obs_version=obs_version)" in train_src,
        "relabel_roots_in_evidence": '"bot_relabel_roots"' in train_src,
    }
    check("script_contract", all(src_checks.values()), src_checks)

    new_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}
    check("old_evidence_sha256_unchanged", old_hashes == new_hashes,
          {"count": len(old_hashes), "equal": old_hashes == new_hashes})

    result = {
        "stage": "ADR-078 stage 0 offline smoke (v3 + DAgger round3)",
        "pass": all(item["pass"] for item in checks),
        "checks": checks,
        "tcp_used": False,
        "game_control_used": False,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[adr078_smoke] {sum(c['pass'] for c in checks)}/{len(checks)} pass -> {OUT}")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
