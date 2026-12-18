r"""ADR-073 stage 0 offline smoke: RuleBot relabel of on-policy replays.

Verifies that the ADR-072 distillation eval replays can be relabelled by
RuleBot (DAgger aggregate states), labels are valid Dir8 moves, the velocity
mask still applies, and the train contract is wired. No TCP, no training.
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
    VELOCITY_SCALAR_COLS,
    episode_files,
    load_bot_relabel_dataset,
    mask_velocity,
    reconstruct_raw,
)
from etg_gym.rule_bot import RuleBot  # noqa: E402

OUT = ROOT / "artifacts" / "adr073_dagger_offline" / "stage0_smoke.json"
REPLAY_ROOT = ROOT / "artifacts" / "adr072_distill" / "sessions" / "eval_20ep"
OLD_EVIDENCE = [
    ROOT / "artifacts" / "adr072_distill" / "bc_eval_20ep.json",
    ROOT / "artifacts" / "adr071_rule_bot" / "bot_eval_20ep.json",
    ROOT / "artifacts" / "adr070_dagger" / "diagnosis_velocity_shortcut.json",
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: Any) -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    old_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}

    eps = load_bot_relabel_dataset(REPLAY_ROOT)
    steps = sum(int(e["steps"]) for e in eps)
    files = episode_files(REPLAY_ROOT)
    check("relabel_dataset_loaded",
          len(eps) == 20 and steps > 2000 and len(files) == 20,
          {"episodes": len(eps), "steps": steps, "source_files": len(files)})

    if eps:
        acts = np.concatenate([e["actions"] for e in eps])
        obs0 = eps[0]["obs"]
        shapes_ok = (obs0["grid"].shape[1:] == (7, 64, 64)
                     and obs0["scalars"].shape[1:] == (20,)
                     and obs0["rays"].shape[1:] == (32,))
        finite_ok = all(bool(np.isfinite(obs0[k]).all()) for k in ("grid", "scalars", "rays"))
        act_ok = bool(((acts >= 0) & (acts < N_ACTIONS)).all())
        check("relabel_obs_and_actions_valid", shapes_ok and finite_ok and act_ok,
              {"shapes": {k: list(obs0[k].shape) for k in ("grid", "scalars", "rays")},
               "actions_unique": sorted(set(acts.tolist()))})

        # label determinism: recompute RuleBot on the first row of episode 1
        first_file = files[0]
        first_row = json.loads(
            [l for l in first_file.read_text(encoding="utf-8").splitlines() if l.strip()][0]
        )
        bot_label = RuleBot().select(reconstruct_raw(first_row))
        check("relabel_label_matches_rulebot",
              int(eps[0]["actions"][0]) == int(bot_label),
              {"dataset_label": int(eps[0]["actions"][0]), "recomputed": int(bot_label)})

        # agreement with the recorded (distilled policy) action should be low
        recorded = []
        for path in files:
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    recorded.append(int(json.loads(line)["action"][0]))
        agree = float(np.mean(np.asarray(recorded) == acts))
        check("relabel_disagrees_with_policy_replay", agree < 0.35,
              {"agreement": round(agree, 4), "n": int(len(acts))})

        # velocity mask applies to relabelled data too
        masked = mask_velocity(eps)
        zero_ok = all(
            float(np.abs(e["obs"]["scalars"][:, list(VELOCITY_SCALAR_COLS)]).max()) == 0.0
            for e in masked
        )
        check("velocity_mask_applies_to_relabel", zero_ok, {"masked_max": 0.0})

    train_src = (ROOT / "scripts" / "bc_train.py").read_text(encoding="utf-8")
    src_checks = {
        "train_relabel_flag": "--bot-relabel-root" in train_src,
        "train_relabel_loader": "load_bot_relabel_dataset" in train_src,
        "train_saves_relabel_meta": '"bot_relabel_steps": int(relabel_steps)' in train_src,
        "train_requires_bot_only": "if args.bot_only:" in train_src,
    }
    check("script_contract", all(src_checks.values()), src_checks)

    new_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}
    check("old_evidence_sha256_unchanged", old_hashes == new_hashes,
          {"count": len(old_hashes), "equal": old_hashes == new_hashes})

    result = {
        "stage": "ADR-073 stage 0 offline smoke",
        "pass": all(item["pass"] for item in checks),
        "checks": checks,
        "tcp_used": False,
        "game_control_used": False,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[adr073_smoke] {sum(c['pass'] for c in checks)}/{len(checks)} pass -> {OUT}")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
