r"""ADR-072 stage 0 offline smoke: rule-bot distillation data + velocity mask.

Verifies bot-demo loading (ADR-071 20-episode replays), the velocity-column
mask placed on BC inputs, and the train/eval contract. No TCP, no training,
no game control, old evidence untouched.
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
    load_bot_dataset,
    mask_velocity,
)

OUT = ROOT / "artifacts" / "adr072_distill" / "stage0_smoke.json"
BOT_ROOT = ROOT / "artifacts" / "adr071_rule_bot" / "sessions" / "eval_20ep"
OLD_EVIDENCE = [
    ROOT / "artifacts" / "adr071_rule_bot" / "bot_eval_20ep.json",
    ROOT / "artifacts" / "adr070_dagger" / "diagnosis_velocity_shortcut.json",
    ROOT / "artifacts" / "adr068_bc_relabel" / "bc_eval_20ep.json",
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: Any) -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    old_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}

    eps = load_bot_dataset(BOT_ROOT)
    steps = sum(int(e["steps"]) for e in eps)
    check("bot_dataset_shape",
          len(eps) == 20 and steps > 10000,
          {"episodes": len(eps), "steps": steps})

    if eps:
        sample = eps[0]
        obs = sample["obs"]
        shapes_ok = (obs["grid"].shape[1:] == (7, 64, 64)
                     and obs["scalars"].shape[1:] == (20,)
                     and obs["rays"].shape[1:] == (32,))
        finite_ok = all(bool(np.isfinite(obs[k]).all()) for k in ("grid", "scalars", "rays"))
        acts = np.concatenate([e["actions"] for e in eps])
        act_ok = bool(((acts >= 0) & (acts < N_ACTIONS)).all())
        check("bot_obs_and_actions_valid", shapes_ok and finite_ok and act_ok,
              {"shapes": {k: list(obs[k].shape) for k in ("grid", "scalars", "rays")},
               "acts_unique": sorted(set(acts.tolist()))})

        # velocity scalars must actually be non-zero in raw loaded data
        raw_vel_nonzero = sum(
            int((np.abs(e["obs"]["scalars"][:, list(VELOCITY_SCALAR_COLS)]) > 1e-6).sum())
            for e in eps
        )
        masked = mask_velocity(eps)
        zero_ok = all(
            float(np.abs(e["obs"]["scalars"][:, list(VELOCITY_SCALAR_COLS)]).max()) == 0.0
            for e in masked
        )
        # other columns untouched
        other_cols = [c for c in range(20) if c not in VELOCITY_SCALAR_COLS]
        other_ok = all(
            np.array_equal(a["obs"]["scalars"][:, other_cols],
                           b["obs"]["scalars"][:, other_cols])
            for a, b in zip(eps, masked)
        )
        # input episodes not mutated
        still_nonzero = sum(
            int((np.abs(e["obs"]["scalars"][:, list(VELOCITY_SCALAR_COLS)]) > 1e-6).sum())
            for e in eps
        )
        check("mask_velocity_zeroes_only_velocity",
              raw_vel_nonzero > 0 and zero_ok and other_ok and still_nonzero == raw_vel_nonzero,
              {"raw_velocity_entries_nonzero": raw_vel_nonzero,
               "masked_max": 0.0, "other_cols_equal": other_ok,
               "input_not_mutated": still_nonzero == raw_vel_nonzero})
    else:
        check("bot_obs_and_actions_valid", False, "no episodes")
        check("mask_velocity_zeroes_only_velocity", False, "no episodes")

    # train/eval script contract
    train_src = (ROOT / "scripts" / "bc_train.py").read_text(encoding="utf-8")
    eval_src = (ROOT / "scripts" / "eval_bc.py").read_text(encoding="utf-8")
    src_checks = {
        "train_bot_flags": "--bot-root" in train_src and "--bot-only" in train_src
                           and "--mask-velocity" in train_src,
        "train_saves_mask_meta": '"mask_velocity": bool(args.mask_velocity)' in train_src,
        "train_uses_mask_fn": "mask_velocity(episodes)" in train_src,
        "eval_reads_mask_meta": 'meta.get("mask_velocity", False)' in eval_src,
        "eval_applies_mask": "VELOCITY_SCALAR_COLS" in eval_src,
    }
    check("script_contract", all(src_checks.values()), src_checks)

    new_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}
    check("old_evidence_sha256_unchanged", old_hashes == new_hashes,
          {"count": len(old_hashes), "equal": old_hashes == new_hashes})

    result = {
        "stage": "ADR-072 stage 0 offline smoke",
        "pass": all(item["pass"] for item in checks),
        "checks": checks,
        "tcp_used": False,
        "game_control_used": False,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[adr072_smoke] {sum(c['pass'] for c in checks)}/{len(checks)} pass -> {OUT}")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
